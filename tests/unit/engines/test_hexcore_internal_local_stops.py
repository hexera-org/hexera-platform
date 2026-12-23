"""INT-tmp14 .. INT-tmp21: the hex core's internal run-ending stops made LOCAL, on synthetic shapes (the heavy steps -
the CAD kernel, the wrap program, the mesher - faked where a real shape would need the lab machine)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import numpy as np
import pytest

from meshpipeline.cad.stl_io import _box_triangles, write_stl_binary


# ---------------------------------------------------------------------------------- INT-tmp14: the plane tie ----
def _decl(name, role, near_mm, **size):
    return {"name": name, "type": role, "near_mm": list(near_mm), **size}


def _two_faced_record(*, normals: bool):
    # two 100 x 300 mm mouths 25 mm apart along z, facing opposite ways; their centres 15 mm apart - a hint 130 mm off
    # to the side is nearly as near to both (132 against 134 mm)
    ops = {"inlet": {"area": 0.03, "centroid": [-0.2174, -0.1625, -0.1960]},
           "outlet_1": {"area": 0.03, "centroid": [-0.2174, -0.1625, -0.2110]},
           "outlet_2": {"area": 0.004, "centroid": [0.0, 0.0, 0.117]}}
    if normals:
        ops["inlet"]["plane_normal"] = [0.0, 0.0, 1.0]
        ops["outlet_1"]["plane_normal"] = [0.0, 0.0, -1.0]
    stls = {"wall": "w.stl", **{k: f"{k}.stl" for k in ops}}
    return {"openings": ops, "stls": stls, "bbox_min": [-0.345, -0.35, -0.312], "bbox_max": [0.345, 0.24, 0.177]}


def _intake():
    return [_decl("inlet", "inlet", (-112.74, -81.74, -196.0), width_mm=300, height_mm=100),
            _decl("outlet_1", "outlet", (-112.74, -81.74, -211.0), width_mm=300, height_mm=100),
            _decl("outlet_2", "outlet", (0, 0, 117), diameter_mm=73), {"name": "wall", "type": "wall"}]


def test_a_hint_between_two_opposite_mouths_binds_the_one_whose_plane_it_lies_on():
    from meshpipeline.engines.port_binding import BindError, bind_intake
    with pytest.raises(BindError, match="decisively"):
        bind_intake(_two_faced_record(normals=False), _intake())
    out, wall, _note = bind_intake(_two_faced_record(normals=True), _intake())
    ports = {p["name"]: p["engine_key"] for p in out["binding"]["ports"]}
    assert ports == {"inlet": "inlet", "outlet_1": "outlet_1", "outlet_2": "outlet_2"} and wall == "wall"


def test_two_mouths_side_by_side_on_one_face_still_tie():
    from meshpipeline.engines.port_binding import _plane_pick
    two = [("a", (0.01, (0.0, 0.0, 0.0), None)), ("b", (0.01, (0.05, 0.0, 0.0), None))]
    ops = {"a": {"plane_normal": [0, 0, 1]}, "b": {"plane_normal": [0, 0, 1]}}
    assert _plane_pick((0.025, 0.0, 0.0), two, ops) is None          # both planes through the hint
    assert _plane_pick((0.025, 0.0, 0.0), two, {"a": {}, "b": {}}) is None   # no plane known: the tie stands
    ops2 = {"a": {"normal": [0, 0, 1]}, "b": {"normal": [1, 0, 0]}}
    two2 = [("a", (1e-4, (0, 0, 0), None)), ("b", (1e-4, (0.02, 0, 0), None))]
    assert _plane_pick((0.0, 0.0, 0.001), two2, ops2) == 0             # on a's plane, 20 mm off b's
    assert _plane_pick((0.02, 0.0, 0.01), two2, ops2) == 1             # on b's plane, 10 mm off a's


def test_a_b_rep_lid_gets_its_plane_but_never_an_out_of_the_fluid_normal(tmp_path):
    from meshpipeline.cad.alpha_wrap.inside_stage import with_normals
    lid = tmp_path / "inlet.stl"
    write_stl_binary(lid, [((0, 0, 0.1), (1, 0, 0.1), (0, 1, 0.1)), ((1, 0, 0.1), (1, 1, 0.1), (0, 1, 0.1))])
    t = {"openings": {"inlet": {"area": 1.0, "centroid": [0.5, 0.5, 0.1]}}, "stls": {"inlet": str(lid)}}
    got = with_normals(t)["openings"]["inlet"]
    assert "normal" not in got and abs(abs(got["plane_normal"][2]) - 1.0) < 1e-6


# ------------------------------------------------------------------ INT-tmp18/19/20: the inside wrap's refusals ----
def _box_stl(path: Path, lo, hi):
    write_stl_binary(path, [tuple(map(tuple, t)) for t in np.asarray(_box_triangles(lo, hi), float)])


def _fake_wall(names: list[str], record: dict | None = None):
    from meshpipeline.cad.alpha_wrap.inside import InsideWall, Opening
    T = np.asarray(_box_triangles((0, 0, 0), (10, 10, 40)), float)
    V, inv = np.unique(T.reshape(-1, 3), axis=0, return_inverse=True)
    F = inv.reshape(-1, 3)
    C = V[F].mean(axis=1)
    labels = np.zeros(len(F), np.int64)
    labels[np.isclose(C[:, 2], 0.0)] = 1
    labels[np.isclose(C[:, 2], 40.0)] = 2
    ops = [Opening(n, "inlet" if k == 0 else "outlet", np.array([5.0, 5.0, 0.0 if k == 0 else 40.0]), 5.0, 10.0,
                   100.0, np.array([0.0, 0.0, -1.0 if k == 0 else 1.0])) for k, n in enumerate(names)]
    rec = {"alpha_mm": 1.0, "offset_mm": 0.1, "distances": {}, **(record or {})}
    return InsideWall(V=V, F=F, labels=labels, openings=ops, interior=np.array([5.0, 5.0, 20.0]), record=rec)


def _wrap_ws(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    _box_stl(ws / "input.stl", (0, 0, 0), (0.01, 0.01, 0.04))
    patches = [{"name": "inlet", "type": "inlet", "diameter_mm": 8, "near_mm": [5, 5, 0]},
               {"name": "outlet_1", "type": "outlet", "diameter_mm": 8, "near_mm": [5, 5, 40]},
               {"name": "outlet_2", "type": "outlet", "diameter_mm": 8, "near_mm": [5, 0, 20]},
               {"name": "wall", "type": "wall"}]
    return ws, patches


def test_openings_the_wrap_cannot_reach_stop_it_named_and_placed(tmp_path, monkeypatch):
    from meshpipeline.cad.alpha_wrap import inside as IW
    from meshpipeline.cad.alpha_wrap import inside_stage as IS
    from meshpipeline.cad.internal_surface import InternalSurfaceError
    ws, patches = _wrap_ws(tmp_path)
    calls = []

    def wrap(T, ops, workdir, **kw):
        calls.append([o.name for o in ops])
        assert "timeout_s" not in kw                                   # INT-tmp48: the wrap holds no clock
        raise IW.InsideRefused("not_reached", "The wrap could not get into outlet_2 ...", {"refusal": {
            "names": ["outlet_2"], "at": [5.0, 0.0, 20.0]}}, users=True)
    monkeypatch.setattr(IW, "wrap_inside", wrap)
    with pytest.raises(InternalSurfaceError, match="outlet_2") as got:
        IS.stage_by_inside_wrap(ws, ws / "_stls", intake_patches=patches, why="test")
    assert calls == [["inlet", "outlet_1", "outlet_2"]] and got.value.at_mm == [[5.0, 0.0, 20.0]]


def test_the_staging_holds_no_clock():
    # INT-tmp21 as amended by INT-tmp48: no staging deadline, no share of the job's time, no guard clock on the CAD
    # kernel's try - each runs while it progresses and gives way only on a stall or a crawl
    from meshpipeline.cad.alpha_wrap import inside_stage as S
    from meshpipeline.engines.bodyfit import internal as I
    for gone in ("plan_staging_clock", "fluid_guard_s", "plan_clock_s", "FLUID_GUARD_S", "FLUID_GUARD_FOLLOWED_S",
                 "FLUID_BUDGET_SHARE", "STAGING_BUDGET_SHARE"):
        assert not hasattr(I, gone), gone
    assert not hasattr(S, "clocked") and I.FLUID_KIND == "fluid"


def test_a_stalled_cad_kernel_build_says_what_it_was_at_and_where(tmp_path, monkeypatch):
    from meshpipeline.engines import progress_watch as PW
    from meshpipeline.engines import watched_step as WS
    from meshpipeline.engines.bodyfit import fluid_solid as FS
    from meshpipeline.engines.bodyfit import internal as I
    t = [0.0]
    w = PW.Watch(I.FLUID_KIND, clock=lambda: t[0], plain=I.FLUID_PLAIN)
    t[0] = 2 * PW.STAGE_KINDS[I.FLUID_KIND].window_s
    assert w.stuck() is not None

    def stopped(args, kind, **kw):
        assert kind == I.FLUID_KIND and "timeout" not in kw
        (tmp_path / FS.DOING_FILE).write_text(json.dumps({"step": "lids", "words": FS.DOING["lids"], "done": 17, "of": 729,
                                                          "opening": "outlet_18", "at_mm": [1.0, 2.0, 3.0]}))
        raise WS.StepStopped(args, w.record(stopped="process group"))
    monkeypatch.setattr(WS, "run_step", stopped)
    rec = I.build_fluid(tmp_path, {"cad": "x"})
    assert rec["ok"] is False and rec["code"] == "stalled" and rec["stopped"] == "stall"
    assert rec["words"].endswith("so it was stopped while putting a lid on each opening (17 of 729 done).")
    assert rec["words"].startswith(rec["watch"]["words"].rstrip(".")) and "another way" not in rec["words"]
    assert rec["problem"]["at_mm"] == [1.0, 2.0, 3.0] and rec["problem"]["openings"] == ["outlet_18"]
    assert rec["problem"]["kind"] == "ours"
    assert json.loads((tmp_path / FS.RECORD_FILE).read_text())["code"] == "stalled"


def test_a_stall_tells_what_the_try_before_it_had_found(tmp_path, monkeypatch):
    # the bodies could not be cut and the kernel named the places; the slower cut face by face then got stuck: both are told
    from meshpipeline.engines import progress_watch as PW
    from meshpipeline.engines import watched_step as WS
    from meshpipeline.engines.bodyfit import fluid_solid as FS
    from meshpipeline.engines.bodyfit import internal as I
    t = [0.0]
    w = PW.Watch(I.FLUID_KIND, clock=lambda: t[0], plain=I.FLUID_PLAIN)
    t[0] = 2 * PW.STAGE_KINDS[I.FLUID_KIND].window_s
    assert w.stuck() is not None

    def stopped(args, kind, **kw):
        doing = FS._Doing(tmp_path)
        doing.know(FS._Stop("occ_failed", {"places_mm": [[4.0, 5.0, 6.0]]}, seen=": it found 1 place where faces cross"))
        doing("cut", parts="1940 faces", lids=729)
        raise WS.StepStopped(args, w.record(stopped="process group"))
    monkeypatch.setattr(WS, "run_step", stopped)
    rec = I.build_fluid(tmp_path, {"cad": "x"})
    assert "while cutting the part's 1940 faces and its 729 lids with each other. A try before it failed: " in rec["words"]
    assert rec["words"].endswith("it found 1 place where faces cross.") and rec["problem"]["places_mm"] == [[4.0, 5.0, 6.0]]


def _big_plate_part(side_mm: float):
    # a 10 mm tube 100 mm long (its two mouths the openings) beside a thin plate side_mm square: the plate's area makes
    # the wall's face count, the tube's mouths the smallest opening
    tube = []
    a = np.linspace(0, 2 * np.pi, 33)
    for k in range(32):
        p0 = (5 * np.cos(a[k]), 5 * np.sin(a[k]))
        p1 = (5 * np.cos(a[k + 1]), 5 * np.sin(a[k + 1]))
        tube += [((p0[0], p0[1], 0), (p1[0], p1[1], 0), (p1[0], p1[1], 100)),
                 ((p0[0], p0[1], 0), (p1[0], p1[1], 100), (p0[0], p0[1], 100))]
    plate = np.asarray(_box_triangles((1000, 0, 0), (1000 + side_mm, side_mm, 1)), float)
    return np.concatenate([np.asarray(tube, float), plate])


@pytest.mark.parametrize("side,coarsened", [(5000.0, True), (8000.0, False)])
def test_a_part_too_big_for_the_wrap_is_wrapped_once_coarser_or_refused_past_half_its_opening(
        tmp_path, monkeypatch, side, coarsened):
    from meshpipeline.cad.alpha_wrap import inside as IW
    T = _big_plate_part(side)
    ops = IW.openings_of([{"name": "inlet", "type": "inlet", "diameter_mm": 10, "near_mm": [0, 0, 0]},
                          {"name": "outlet", "type": "outlet", "diameter_mm": 10, "near_mm": [0, 0, 100]}])

    def plane(loc, part_T, o, diag):
        o.normal = np.array([0.0, 0.0, -1.0 if o.centre[2] < 50 else 1.0])
        o.lid_radius = 1.5 * o.half
    monkeypatch.setattr(IW, "find_plane", plane)
    monkeypatch.setattr(IW, "place_seed", lambda sd, o, offset, *a, **k: o.centre - 2.0 * o.normal)
    ran = []

    def program(*a, **kw):
        ran.append(a[3])
        return {"ok": False, "why": "stopped in the test"}
    with pytest.raises(IW.InsideRefused) as err:
        IW.wrap_inside(T, ops, tmp_path / "w", program=program, log=lambda s: None)
    rec = json.loads((tmp_path / "w" / "inside_wrap_record.json").read_text())
    if coarsened:
        assert err.value.code == "program" and ran and rec["coarsened"]["rule"] == "INT-tmp20"
        assert 2.5 < rec["coarsened"]["alpha_mm"] <= 5.0 and ran[0] == pytest.approx(rec["coarsened"]["alpha_mm"], rel=1e-3)
    else:
        assert err.value.code == "too_big" and not ran


def test_a_far_wall_and_a_coarser_wrap_are_said_on_the_delivery():
    from meshpipeline.cad.alpha_wrap.words import inside_delivered_words
    w = inside_delivered_words({"far": {"p95_mm": 24.2, "limit_mm": 3.0, "max_mm": 40.0,
                                        "worst_at_mm": [548.9, -319.6, 220.5], "rule": "INT-tmp18"},
                                "coarsened": {"alpha_mm": 17.4, "from_mm": 4.4, "d_min_mm": 35.1}}, "test")
    assert "up to 24.2 mm" in w and "(548.9, -319.6, 220.5)" in w and "follows the wrap" in w
    assert "wrapped coarser than usual" in w and "35.1 mm" in w


def test_the_worst_spot_of_a_far_wall_is_where_it_lies_farthest_off_the_part():
    from meshpipeline.cad.alpha_wrap.inside import _worst_wall_spot
    from meshpipeline.cad.surface_wrap import SurfaceDistance
    part = np.asarray(_box_triangles((0, 0, 0), (10, 10, 10)), float)
    wall = np.asarray(_box_triangles((0, 0, 0), (10, 10, 13)), float)     # its top 3 mm off the part
    V, inv = np.unique(wall.reshape(-1, 3), axis=0, return_inverse=True)
    at = _worst_wall_spot(SurfaceDistance(part, 0.1), V, inv.reshape(-1, 3))
    assert at is not None and at[2] == pytest.approx(13.0, abs=0.01)


# ------------------------------------------------------------- finding the fluid: one way, and what fails is a stop ----
def _staged_ws(tmp_path):
    ws = tmp_path / "ws"
    (ws / "_internal_stls").mkdir(parents=True)
    box = np.asarray(_box_triangles((0, 0, 0), (0.01, 0.01, 0.04)), float)
    C = box.mean(axis=1)
    parts = {"wall": box[~np.isclose(C[:, 2], 0.0) & ~np.isclose(C[:, 2], 0.04)],
             "inlet": box[np.isclose(C[:, 2], 0.0)], "outlet": box[np.isclose(C[:, 2], 0.04)][:1],
             "outlet_2": box[np.isclose(C[:, 2], 0.04)][1:]}
    stls = {}
    with open(ws / "fluid_boundary.stl", "w", encoding="utf-8") as fh:
        from meshpipeline.cad.stl_io import _write_solid
        for n, t in parts.items():
            p = ws / "_internal_stls" / f"{n}.stl"
            write_stl_binary(p, t)
            stls[n] = p.relative_to(ws).as_posix()
            _write_solid(fh, n, [tuple(map(tuple, x)) for x in t])
    rec = {"openings": {n: {"area": 5e-5, "centroid": [0.005, 0.005, 0.0 if n == "inlet" else 0.04]}
                        for n in ("inlet", "outlet", "outlet_2")},
           "roles": {"inlet": "inlet", "outlet": "outlet", "outlet_2": "outlet"}, "stls": stls, "wall_name": "wall",
           "interior_point": [0.005, 0.005, 0.02], "wall_bounds_fluid": True}
    return ws, rec


def _stage_ws(tmp_path, monkeypatch, said):
    """A staged run for engines/bodyfit/internal.stage_fluid, the fluid found once a run for Opus: everything after
    the fluid is built (passages, the metal check, the region check) passes through, and what it keeps is caught."""
    from meshpipeline.engines.bodyfit import driver as D
    from meshpipeline.engines.bodyfit import internal as I
    from meshpipeline.engines.bodyfit import region_sanity as RS
    from meshpipeline.engines.bodyfit.staging import CAD_RECORD
    ws, rec = _staged_ws(tmp_path)
    (ws / CAD_RECORD).write_text("{}")
    kept = []

    async def tell(publish, text, op):
        said.append(op)
    monkeypatch.setattr(D, "_tell", tell)
    monkeypatch.setattr(I, "passages", lambda ws_, state, r, fluid: (r, fluid, {}, []))
    monkeypatch.setattr(I, "seed_in_metal", lambda *a, **kw: None)
    monkeypatch.setattr(RS, "check", lambda *a, **kw: {"ok": True})
    monkeypatch.setattr(I, "keep_staged", lambda ws_, r, fluid, region, made: kept.append((r, fluid)))
    return ws, rec, I, kept


def _find(I, ws):
    return asyncio.run(I.stage_fluid(ws, {"intake_patches": []}, job_id="t", publish=None))


def _way(ws, how, **more):
    from meshpipeline.engines.workspace_facts import FLUID_WAY_FILE
    (ws / FLUID_WAY_FILE).write_text(json.dumps({"how": how, **more}))


def _no_wrap(monkeypatch):
    from meshpipeline.cad.alpha_wrap import inside_stage as IST
    monkeypatch.setattr(IST, "stage_by_inside_wrap", lambda *a, **kw: pytest.fail("wrapped by code"))


def test_a_staging_that_failed_is_the_stop_with_its_places(tmp_path, monkeypatch):
    from meshpipeline.engines.port_binding import BindError
    ws, rec, I, kept = _stage_ws(tmp_path, monkeypatch, [])
    _no_wrap(monkeypatch)
    stops = [RuntimeError("the B-rep could not be read"), BindError("'vent' matches no opening", at_mm=[[1.0, 2.0, 3.0]])]
    monkeypatch.setattr(I, "build_fluid", lambda *a, **kw: pytest.fail("built a CAD fluid after the staging failed"))
    monkeypatch.setattr(I, "stage", lambda *a, **kw: (_ for _ in ()).throw(stops[0]))
    got = _find(I, ws)
    assert not got["ok"] and got["why"] == "staging" and "B-rep could not be read" in got["words"] and not kept
    monkeypatch.setattr(I, "stage", lambda *a, **kw: (_ for _ in ()).throw(stops[1]))
    got = _find(I, ws)
    assert got["problem"]["at_mm"] == [[1.0, 2.0, 3.0]] and json.loads((ws / I.STAGING_STOP).read_text())["words"] == got["words"]


def test_a_leak_is_the_stop_with_its_place_and_width_and_nothing_is_closed(tmp_path, monkeypatch):
    from meshpipeline.cad.internal_surface import InternalSurfaceError
    ws, rec, I, kept = _stage_ws(tmp_path, monkeypatch, [])
    stop, calls = InternalSurfaceError("the closed fluid boundary leaks"), []
    stop.leak = {"at_mm": [50.0, 0.0, 200.0], "width_mm": 0.4, "passage_mm": 5.0}

    def stage(*a, **kw):
        calls.append(1)
        raise stop
    monkeypatch.setattr(I, "stage", stage)
    before = {p.name for p in ws.iterdir()}
    got = _find(I, ws)
    assert got["why"] == "leak" and got["problem"]["at_mm"] == [[50.0, 0.0, 200.0]] and got["problem"]["width_mm"] == 0.4
    assert calls == [1] and not kept
    assert not {"closed_holes.json", "leak_closing.json"} & ({p.name for p in ws.iterdir()} - before)


def test_a_fluid_the_cad_kernel_could_not_build_is_the_stop(tmp_path, monkeypatch):
    ws, rec, I, kept = _stage_ws(tmp_path, monkeypatch, [])
    _no_wrap(monkeypatch)
    monkeypatch.setattr(I, "stage", lambda *a, **kw: rec)
    monkeypatch.setattr(I, "fluid_job", lambda ws_, r: {"cad": "x"})
    built = []
    monkeypatch.setattr(I, "build_fluid", lambda ws_, job, **kw: (built.append((job, kw)), {
        "ok": False, "code": "cap_failed", "problem": {"words": "the rim of outlet is not a closed loop", "at_mm": [[5, 5, 40]]}})[1])
    got = _find(I, ws)
    assert built == [({"cad": "x"}, {})]                                # once, and no guard clock passed (INT-tmp48)
    assert not got["ok"] and got["why"] == "cap_failed" and got["problem"]["at_mm"] == [[5, 5, 40]] and not kept
    assert json.loads((ws / I.OUTCOME_FILE).read_text())["stepped_aside"] == "cap_failed"


def test_each_way_opus_can_choose_is_taken_and_no_other(tmp_path, monkeypatch):
    ws, rec, I, kept = _stage_ws(tmp_path, monkeypatch, [])
    monkeypatch.setattr(I, "stage", lambda *a, **kw: dict(rec))
    monkeypatch.setattr(I, "fluid_job", lambda ws_, r: {"cad": "x"})
    jobs = []
    monkeypatch.setattr(I, "build_fluid", lambda ws_, job, **kw: (jobs.append(job), {"ok": True})[1])
    monkeypatch.setattr(I, "write_solid_boundary", lambda *a: None)
    for how in ("staged_wall", "part_triangles"):
        _way(ws, how)
        got = _find(I, ws)
        assert got["ok"] and got["fluid"]["triangle_wall"] and not jobs, how
        assert got["fluid"]["volume_m3"] == pytest.approx(0.01 * 0.01 * 0.04, rel=1e-6)
    _way(ws, "kernel_solid")
    assert _find(I, ws)["ok"] and jobs == [{"cad": "x", "any_volume": True}]
    # the staged wall is asked for where it is the part's whole skin: said, never meshed
    _way(ws, "staged_wall")
    monkeypatch.setattr(I, "stage", lambda *a, **kw: {**rec, "wall_bounds_fluid": False})
    got = _find(I, ws)
    assert not got["ok"] and "whole skin" in got["words"]


def test_an_opening_that_leads_to_no_flow_is_a_stop_with_its_place(tmp_path, monkeypatch):
    from meshpipeline.engines.bodyfit import triangle_wall as TW
    ws, rec, I, kept = _stage_ws(tmp_path, monkeypatch, [])
    monkeypatch.undo()
    monkeypatch.setattr(I, "stage", lambda *a, **kw: dict(rec))
    monkeypatch.setattr(TW, "split_passages", lambda ws_, rec_, patches: {
        "rec": rec_, "refusal": "'outlet_2': it opens into a thin closed pocket", "openings": ["outlet_2"]})
    _way(ws, "staged_wall")
    got = _find(I, ws)
    assert not got["ok"] and got["why"] == "into_nothing" and "pocket" in got["words"]
    assert got["problem"]["openings"] == ["outlet_2"] and got["problem"]["at_mm"] == [[5.0, 5.0, 40.0]]


# ------------------------------------------------------------------ INT-tmp17: local fixes on the mesh side ----
def _closed_boxes(*boxes):
    V, F = [], []
    for lo, hi in boxes:
        t = np.asarray(_box_triangles(lo, hi), float).reshape(-1, 3)
        u, inv = np.unique(t.round(9), axis=0, return_inverse=True)
        F.append(inv.reshape(-1, 3) + sum(len(v) for v in V))
        V.append(u)
    return np.vstack(V), np.vstack(F)


def test_an_inside_wall_that_did_not_come_clean_stops_with_its_places():
    # a piece cut off by the remesh, a hole and an edge used three times: each named where it is, nothing dropped or patched
    from meshpipeline.cad.alpha_wrap.gate import checks
    from meshpipeline.engines.bodyfit.internal_mesh import FAILED, _not_clean
    V, F = _closed_boxes(((0, 0, 0), (100, 10, 10)), ((200, 0, 0), (201, 1, 1)))
    rec: dict = {}
    assert _not_clean(rec, checks(V, F), V, F) == FAILED
    assert rec["spot"]["kind"] == "not_closed" and "in 2 separate pieces" in rec["why"]
    assert [p["at_mm"] for p in rec["spot"]["places"]] == [[200.5, 0.5, 0.5]] and rec["spot"]["why"] == rec["why"]
    V, F = _closed_boxes(((0, 0, 0), (100, 10, 10)))
    rec = {}
    _not_clean(rec, checks(V, F[1:]), V, F[1:])
    assert rec["spot"]["kind"] == "open_edges" and len(rec["spot"]["places"]) == 1
    fin = np.vstack([F, [[F[0][0], F[0][1], F[-1][2] if F[-1][2] not in F[0] else F[-1][0]]]])
    rec = {}
    _not_clean(rec, checks(V, fin), V, fin)
    assert "shared by more than two triangles" in rec["why"] and rec["spot"]["places"]


def test_a_space_that_gives_no_mesh_stops_the_build_there_with_its_place(tmp_path, monkeypatch):
    from meshpipeline.engines.bodyfit import internal_run as IR
    from meshpipeline.engines.bodyfit import runner as R
    spaces = [{"stl": f"{n}.stl", "openings": [f"inlet_{n}", f"outlet_{n}"], "volume_m3": 1e-6} for n in "abc"]
    for s in spaces:
        (tmp_path / s["stl"]).write_text("solid x\nendsolid x\n")
    spec = {"wall_name": "wall", "ports": [], "spaces": spaces, "layers": 0}
    ran = []

    def one(sub, sub_spec, **kw):
        ran.append(sub.name)
        (sub / "constant" / "polyMesh").mkdir(parents=True, exist_ok=True)
        (sub / "constant" / "polyMesh" / "owner").write_text("x")          # an older mesh in the folder counts for nothing
        if sub.name == "s2":
            spot = {"kind": "face", "why": "face 7 could not be meshed", "places": [{"at_mm": [1.0, 2.0, 3.0]}]}
            return {"rc": 1, "out_of_memory": True, "used_gib": 61.0,
                    "bodyfit": {"surface": {"ok": False, "why": "the wall could not be meshed", "spot": spot}}}
        return {"rc": 0, "bodyfit": {"pick": {"route": "iP"}, "built": {"cells": 10}}}
    monkeypatch.setattr(IR, "_run_one", one)
    monkeypatch.setattr(R, "_write_system", lambda ws: None)
    out = IR.run_spaces(tmp_path, spec, spaces, bashrc="/dev/null")
    assert ran == ["s1", "s2"] and out["rc"] != 0 and out["out_of_memory"] and out["used_gib"] == 61.0
    surf = out["bodyfit"]["surface"]
    assert surf["space"] == 2 and surf["openings"] == ["inlet_b", "outlet_b"] and "could not be meshed" in surf["why"]
    assert surf["spot"]["places"] == [{"at_mm": [1.0, 2.0, 3.0]}] and surf["spot"]["space"] == 2
    assert "spaces_not_meshed" not in out["bodyfit"]


def test_a_builds_local_fixes_are_told_to_opus(tmp_path):
    from meshpipeline.engineer.routes.hexcore_internal import local_fixes
    rep = {"surface": {"pieces_dropped": {"words": "1 small closed piece ... left out of the mesh"}}}
    (tmp_path / "native.json").write_text(json.dumps({"rc": 0, "bodyfit": rep}))
    assert local_fixes(tmp_path) == ["1 small closed piece ... left out of the mesh"]
    assert local_fixes(tmp_path / "nothing") == []
