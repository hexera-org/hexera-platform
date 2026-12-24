"""A CFD wall that fails stops the build for Opus, which fixes the spot or decides a wrap (Areen, 22 Dec)."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from tests.unit.engineer.recorded import SAID

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import cfd_wall as CW
from meshpipeline.engineer.controls import Checker
from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
from meshpipeline.engines.bodyfit import wall_spot as WS
from meshpipeline.sandbox import picture_jail

SPEC = {"wall_m": 0.004, "min_m": 0.0005, "far_m": 0.5, "wall_name": "body", "curvature_points": 12}


@pytest.fixture(scope="module")
def block(tmp_path_factory):
    """A block with a hole through it, as the case holds its CAD."""
    import gmsh
    ws = tmp_path_factory.mktemp("cad")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        o = gmsh.model.occ
        o.cut([(3, o.addBox(0, 0, 0, 40, 40, 20))], [(3, o.addCylinder(20, 20, -1, 0, 0, 22, 8))])
        o.synchronize()
        gmsh.write(str(ws / "body.step"))
    finally:
        gmsh.finalize()
    return ws / "body.step"


def _surface(ws: Path, spec: dict) -> tuple[int, dict]:
    rec: dict = {}
    return BM.surface(ws, spec, {"file": "body.step", "to_metres": 0.001}, rec), rec


def _case(tmp_path: Path, block: Path) -> Path:
    (tmp_path / "body.step").write_bytes(block.read_bytes())
    return tmp_path


def _of(z, i):
    return z["xyz"].reshape(-1, 3)[z["node_start"][i]:z["node_start"][i + 1]]


@pytest.fixture()
def stopped(tmp_path, block, monkeypatch):
    """The wall stops on two faces that gmsh left empty: the block's top and the hole."""
    ws = _case(tmp_path, block)
    real, gone = BM._mesh_wall, {}

    def leaves_two(gmsh, spec, rec, wall):
        real(gmsh, spec, rec, wall)
        assert "faces" not in gone, "the wall was meshed a second time by itself"
        two = [s for _d, s in gmsh.model.getEntities(2)
               if gmsh.model.getType(2, s) == "Cylinder" or gmsh.model.occ.getCenterOfMass(2, s)[2] > 19.9]
        assert len(two) == 2
        gmsh.model.mesh.clear([(2, s) for s in two])
        gone["faces"] = two
        raise RuntimeError("Impossible to mesh periodic surface")
    monkeypatch.setattr(BM, "_mesh_wall", leaves_two)
    rc, rec = _surface(ws, dict(SPEC))
    monkeypatch.setattr(BM, "_mesh_wall", lambda *a: pytest.fail("the kept surface was made again from the start"))
    return ws, rc, rec, gone["faces"]


def test_a_failed_wall_stops_with_its_places_and_keeps_the_rest(stopped):
    ws, rc, rec, _f = stopped
    assert rc == BM.NOT_CLOSED and not (ws / BM.SURFACE_STL).exists()
    got = rec["spot"]
    assert got["kind"] == "faces" and got["count"] == 2 and got["surface_kept"], got
    assert any(abs(p["at_mm"][2] - 20) < 0.01 for p in got["places"]), got
    assert (ws / WS.JOINED).exists() and (ws / WS.KEPT).exists()
    ways = CW.ways({**got, "faces": ["F6"]})
    assert list(ways) == ["size", "again", "script", "wrap", "repair"] and not any(w.cannot for w in ways.values())


def test_the_faces_are_meshed_again_on_the_kept_surface(stopped):
    ws, _rc, rec, faces = stopped
    z0 = WS.load(ws)
    top = [[x, y, 20.0, 0, 0, 1] for x in np.linspace(1, 39, 30) for y in np.linspace(1, 39, 30)
           if (x - 20) ** 2 + (y - 20) ** 2 > 66]
    rc, rec = _surface(ws, {**SPEC, WS.RESUMED: True, WS.FIXES: [
        {"id": "C1", "faces": ["F6"], "mesher": "meshadapt", "pts_mm": [top]}]})
    assert rc == 0 and rec["resumed"] and rec["fixes"][0]["done"], rec
    assert rec["open_edges"] == 0 and (ws / BM.SURFACE_STL).exists()
    from meshpipeline.cad.alpha_wrap.mesh_ops import read_stl
    X = np.unique(read_stl(ws / BM.SURFACE_STL).reshape(-1, 3).round(4), axis=0)
    have = {tuple(p) for p in X}
    ents = [tuple(e) for e in z0["entities"].tolist()]
    side = next(i for i, (d, t) in enumerate(ents) if d == 2 and t not in faces and abs(z0["place"][i][0]) < 1e-6)
    kept = _of(z0, side)
    assert len(kept) > 20 and np.mean([tuple(p) in have for p in kept.astype(np.float32).astype(float).round(4)]) > 0.9


def test_a_fix_that_misses_stops_again_and_never_wraps(stopped):
    ws, _rc, _rec, _f = stopped
    rc, rec = _surface(ws, {**SPEC, WS.RESUMED: True, WS.FIXES: [
        {"id": "C1", "faces": ["F1"], "mesher": "meshadapt", "pts_mm": [[[500.0, 0, 0, 0, 0, 1], [501.0, 0, 0, 0, 0, 1]]]}]})
    assert rc != 0 and rec["fixes"][0]["done"] is False and rec["spot"]["kind"] == "faces", rec


def test_open_rims_are_placed_and_the_longest_comes_first():
    # a square sheet with a small hole: two rims
    n = 11
    V = np.array([[x, y, 0.0] for y in range(n) for x in range(n)], float)
    F = []
    for y in range(n - 1):
        for x in range(n - 1):
            if (x, y) == (3, 3):
                continue
            a = y * n + x
            F += [[a, a + 1, a + n + 1], [a, a + n + 1, a + n]]
    places, count = WS.open_places(V, np.array(F))
    assert count == 2 and places[0]["rim_mm"] == 40.0 and places[1]["rim_mm"] == 4.0
    assert places[1]["at_mm"] == [3.5, 3.5, 0.0]


def test_the_runner_stops_and_does_not_wrap(tmp_path, monkeypatch):
    from meshpipeline.engines.bodyfit import runner as R
    from meshpipeline.engines.bodyfit import wrapped_run as WRP
    (tmp_path / "bodyfit_cad.json").write_text("{}")
    monkeypatch.setattr(R.P, "read_spec", lambda ws: {"wall_m": 0.01, "wrap": {"allowed": True}})
    monkeypatch.setattr(R, "_write_system", lambda ws: None)
    monkeypatch.setattr(BM, "tier_cpus", lambda spec: 1)
    monkeypatch.setattr(WRP, "wrap", lambda *a, **k: pytest.fail("code wrapped the part by itself"))
    spot = WS.spot("not_closed", "a hole", [{"at_mm": [1, 2, 3], "on_mm": [[1, 2, 3]]}])
    monkeypatch.setattr(R, "_surface_step", lambda ws, **k: (R.NOT_CLOSED_RC, {"spot": spot}))
    out = R._run_bodyfit_once(tmp_path)
    assert out["rc"] != 0 and out["bodyfit"]["wall_stop"]["kind"] == "not_closed"


def _job(tmp_path, bid, controls):
    out = tmp_path / "builds" / bid
    (out / "case").mkdir(parents=True)
    job = {"out": str(out), "controls": controls}
    (out / "job.json").write_text(json.dumps(job))
    return job, out


def test_opus_chooses_the_wrap_and_only_then(tmp_path):
    _j, b1 = _job(tmp_path, "b1", [])
    (b1 / CW.FILE).write_text(json.dumps({"kind": "join"}))
    plan: dict = {"wrap": {"allowed": True}}
    job, out = _job(tmp_path, "b2", [])
    CW.carry(job, plan, [], out / "case", tmp_path / "none.npz", [])
    assert not WS.chosen(plan)
    wrap = [{"id": "C1", "op": "fix_wall", "how": "wrap", "base": "b1", "note": "small gaps do not matter"}]
    rows: list = []
    CW.carry(job, plan, wrap, out / "case", tmp_path / "none.npz", rows)
    assert WS.chosen(plan) and plan["wrap"]["reason"] == "join" and rows[0]["done"]


def test_a_script_needs_the_surface_it_was_written_for(tmp_path):
    _job(tmp_path, "b1", [{"id": "C1", "op": "size", "size_mm": 2}])
    fix = {"id": "C2", "op": "fix_wall", "how": "script", "base": "b1", "faces": ["F1"], "code": "pass"}
    job, out = _job(tmp_path, "b2", [])
    with pytest.raises(RuntimeError, match="other commands changed"):
        CW.carry(job, {}, [fix], out / "case", tmp_path / "none.npz", [])


@pytest.mark.skipif(not picture_jail.available()[0], reason="no jail on this machine")
def test_opus_scripts_the_face_and_the_wall_goes_on(stopped, tmp_path):
    ws, _rc, _rec, _f = stopped
    npz = tmp_path / "scene.npz"
    # the hole's wall and the top, as the part's scene holds them
    import gmsh
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.importShapes(str(ws / WS.JOINED))
        gmsh.model.occ.synchronize()
        gmsh.model.mesh.generate(2)
        X, T, F = np.zeros((int(gmsh.model.mesh.getMaxNodeTag()) + 1, 3)), [], []
        tags, xyz, _p = gmsh.model.mesh.getNodes()
        X[tags.astype(int)] = xyz.reshape(-1, 3)
        for _d, s in gmsh.model.getEntities(2):
            t = gmsh.model.mesh.getElementsByType(2, s)[1].reshape(-1, 3).astype(int)
            T.append(t)
            F.append(np.full(len(t), s))
        two = [s for _d, s in gmsh.model.getEntities(2)
               if gmsh.model.getType(2, s) == "Cylinder" or gmsh.model.occ.getCenterOfMass(2, s)[2] > 19.9]
    finally:
        gmsh.finalize()
    np.savez(npz, X=X, T=np.vstack(T), F=np.concatenate(F))
    said = CW._script(ws, {"faces": [f"F{s}" for s in two], "code": "gmsh.model.mesh.generate(2)\nprint('ok')"}, npz,
                      cores=1)
    assert "meshed by the script" in said
    rc, rec = _surface(ws, {**SPEC, WS.RESUMED: True, WS.FIXES: []})
    assert rc == 0 and rec["resumed"], (said, rec.get("why"), rec.get("spot"), rec.get("open_edges"))


def test_the_command_is_checked():
    c = Checker.__new__(Checker)
    c.places = lambda v, name: None if v else f"{name}: missing"
    got = lambda **k: c.review({"op": "fix_wall", **k})[0]                      # noqa: E731
    assert got(how="wrap") and not got(how="wrap", note="why")
    assert got(how="remesh", faces=["F1"]) and not got(how="remesh", faces=["F1"], mesher="meshadapt")
    assert got(how="remesh", faces=["P1"], size_mm=1) and got(how="script", faces=["F1"]) and got(how="glue")


def _session(tmp_path, monkeypatch, kind="faces", stage="wall surface"):
    from types import SimpleNamespace

    from meshpipeline.engineer.routes.hexcore import HexCore
    from meshpipeline.engineer.session import EngineerSession as Session
    s = Session.__new__(Session)
    s.dir, s.session_id = tmp_path, "sid"
    s.s = {"engine": "bodyfit", "builds": {"b1": {"ok": False}}, "controls": [], "next_control": 1}
    s.t = {"warnings": []}
    s.routes = {"bodyfit": HexCore("x.step")}
    out = tmp_path / "builds" / "b1"
    out.mkdir(parents=True)
    (out / CW.FILE).write_text(json.dumps({"stage": stage, "why": "a hole", "kind": kind, "surface_kept": True}))
    monkeypatch.setattr(Session, "_checker", lambda self: SimpleNamespace(review=lambda c: ([], [])))
    return s


def test_opus_wraps_and_is_told_to_say_so(tmp_path, monkeypatch):
    s = _session(tmp_path, monkeypatch)
    got = s._t_fix_spot({**SAID, "how": "wrap", "why": "the gaps are smaller than the cells"}, None)
    assert got["set"] == "C1" and "wrapped" in got["tell_the_user"] and s.t["spot_next"], got
    assert s.s["controls"][0]["base"] == "b1"


@pytest.mark.parametrize("breaks", ["no_body", "child_ends", "child_raises"])
def test_faces_the_step_died_on_that_could_not_be_read_are_told(tmp_path, monkeypatch, breaks):
    from meshpipeline.engineer.routes import base
    out = tmp_path / "b1"
    (out / "case").mkdir(parents=True)
    (tmp_path / "scene").mkdir()
    (tmp_path / "scene" / "scene.json").write_text("{}")
    np.savez(tmp_path / "scene" / "scene.npz", X=np.eye(3), T=np.array([[0, 1, 2]]), F=np.array([1]))
    if breaks != "no_body":
        (out / "case" / WS.JOINED).write_text("x")

    def child(*_a, **_k):
        if breaks == "child_raises":
            raise RuntimeError("an invented failure")
        return 9, 1.0, "killed: an invented failure"
    monkeypatch.setattr(base, "run_child", child)
    told = CW.tell(tmp_path, out, {"kind": "died", "why": "it died", "suspects": [4, 5]})
    assert "2 face(s)" in told["suspects_not_read"] and "suspects_only" not in told
    assert ("was not kept" if breaks == "no_body" else "an invented failure") in told["suspects_not_read"]


def test_a_way_that_cannot_run_there_is_refused_with_the_fact(tmp_path, monkeypatch):
    s = _session(tmp_path, monkeypatch, kind="join")
    got = s._t_fix_spot({**SAID, "how": "size", "faces": ["F1"], "size_mm": 1, "why": "x"}, None)
    assert "stopped before any face was meshed" in got["refused"] and not s.s["controls"]
    s.s["builds"]["b2"] = {"ok": True}
    assert "refused" in s._t_fix_spot({**SAID, "how": "repair", "why": "x"}, None)


def test_opus_sends_the_cad_to_repair_when_the_run_is_over(tmp_path, monkeypatch):
    from meshpipeline.application import card_rule as CR
    row = {"id": "k", "state": CR.APPROVED, "revision": 2, "kind": "plan", "started": {"job_id": "j"},
           "repair": {"choice": CR.DIRECT}}
    box = {"row": row}
    monkeypatch.setattr(CR, "front", lambda sid: box["row"])
    monkeypatch.setattr(CR, "_write", lambda sid, r: box.update(row=r) or True)
    monkeypatch.setattr(CR, "push_changed", lambda sid: None)
    s = _session(tmp_path, monkeypatch)
    got = s._t_fix_spot({**SAID, "how": "repair", "why": "two holes by the nose"}, None)
    assert got["set"] == "repair" and "spot_next" not in s.t
    assert box["row"]["state"] == CR.APPROVED and box["row"]["repair_next"] == "two holes by the nose"
    back = CR.repair_again("sid", box["row"]["repair_next"], job_id="j")
    assert back["state"] == CR.WAITING and back["repair"]["choice"] == CR.REPAIR and "repair_next" not in back


def test_a_stop_is_told_on_the_parts_faces(tmp_path):
    X = np.array([[0, 0, 0], [10, 0, 0], [10, 10, 0], [0, 10, 0], [0, 0, 9], [10, 0, 9]], float)
    T, F = np.array([[0, 1, 2], [0, 2, 3], [0, 1, 5], [0, 5, 4]]), np.array([4, 4, 7, 7])
    (tmp_path / "scene").mkdir()
    np.savez(tmp_path / "scene" / "scene.npz", X=X, T=T, F=F)
    (tmp_path / "scene" / "scene.json").write_text(json.dumps({"parts": [{"id": "P1", "faces": ["F4"]},
                                                                         {"id": "P2", "faces": ["F7"]}]}))
    out = tmp_path / "builds" / "b1"
    out.mkdir(parents=True)
    told = CW.tell(tmp_path, out, WS.spot("faces", "one face", [{"at_mm": [5, 5, 0], "on_mm": [[6, 5, 0]]}]))
    assert told["faces"] == ["F4"] and told["parts"] == ["P1"] and told["at_mm"] == [[5, 5, 0]]
    assert told["if_wrapped"]["holes_and_gaps_sealed_under_about_mm"] > 0 and CW.read(out) == told


def test_a_step_that_died_goes_on_with_its_fix_set_first(tmp_path, block):
    """Nothing was meshed before it died: the body is kept, and the faces' own mesher and size are set before the wall
    is made."""
    import gmsh
    ws = _case(tmp_path, block)
    rc, plain = _surface(ws, dict(SPEC))
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.importShapes(str(block))
        gmsh.model.occ.synchronize()
        assert WS.keep(gmsh, ws, mesh=False) is False and not (ws / WS.KEPT).exists()
    finally:
        gmsh.finalize()
    top = [[x, y, 20.0, 0, 0, 1] for x in np.linspace(1, 39, 30) for y in np.linspace(1, 39, 30)
           if (x - 20) ** 2 + (y - 20) ** 2 > 66]
    got, rec = _surface(ws, {**SPEC, WS.RESUMED: True, WS.FIXES: [
        {"id": "C1", "faces": ["F6"], "size_mm": 0.7, "mesher": "meshadapt", "pts_mm": [top]}]})
    assert rc == got == 0 and rec["fixes_before"][0]["found"] == 1, rec
    assert rec["triangles"] > 1.3 * plain["triangles"], (rec["triangles"], plain["triangles"])
    # and what it came to is measured on that wall, beside the size asked
    assert "every face has new triangles" in rec["fixes_before"][0]["note"] and "for the 0.7 mm asked" in rec["fixes_before"][0]["note"]


def test_a_part_on_the_ground_is_told_why_no_face_of_it_is_meshed_alone():
    got = WS.from_record({"why": "x", "folded_edges": 3, "folded_at_mm": [[0, 0, 0]]})
    ways = CW.ways(got)
    assert got["kind"] == "folded" and "wall and the floor are made in one go" in ways["size"].cannot == ways["again"].cannot
    assert not any(ways[h].cannot for h in ("script", "wrap", "repair"))


@pytest.mark.parametrize("more,kind,n", [
    ({"non_manifold_edges": 2, "shared_at_mm": [[1, 2, 3], [4, 5, 6]]}, "folded", 2),
    ({"open_edges": 4, "open_places": [{"at_mm": [1.0, 2.0, 3.0], "rim_mm": 8.0, "on_mm": [[1, 2, 3]]}]}, "open_edges", 1),
    ({"floor_twice_mm": [[1, 2, 0]]}, "folded", 1)])
def test_a_wall_on_the_ground_that_shares_edges_or_misses_the_floor_says_where(more, kind, n):
    got = WS.from_record({"why": "x", **more})
    assert got["kind"] == kind and len(got["places"]) == n and got["places"][0]["at_mm"][:2] == [1, 2] and got[WS.IN_ONE_GO]


def test_edges_shared_by_three_faces_stop_the_wall_meshed_once(tmp_path, block, monkeypatch):
    """The edge cells asked stay as asked: no second wall without them, the curves named."""
    from meshpipeline.engines.bodyfit import edge_sizing as ES
    ws, passes = _case(tmp_path, block), []
    real = BM._mesh_wall

    def once(*a):
        passes.append(1)
        return real(*a)

    def shared(g, ws_, spec, rec, marked, bare):
        rec.update(why=BM._shared_edges_words(1), non_manifold_edges=1)
        return BM.FOLDED
    monkeypatch.setattr(BM, "_mesh_wall", once)
    monkeypatch.setattr(BM, "_checked_wall", shared)
    monkeypatch.setattr(ES, "shared_edge_curves", lambda g, T: (1, {1, 2}))
    rc, rec = _surface(ws, dict(SPEC))
    assert rc == BM.FOLDED and passes == [1]
    assert rec["spot"]["kind"] == "folded" and len(rec["spot"]["places"]) == 2 and rec["spot"]["surface_kept"]


def test_open_edges_name_the_face_meshed_in_part_and_a_rim_of_the_body(block):
    import gmsh
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.importShapes(str(block))
        gmsh.model.occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", 5)
        gmsh.model.mesh.generate(2)
        assert WS.open_at(gmsh) == ([], 0)
        top = next(s for _d, s in gmsh.model.getEntities(2) if gmsh.model.occ.getCenterOfMass(2, s)[2] > 19.9)
        gmsh.model.mesh.removeElements(2, top, gmsh.model.mesh.getElementsByType(2, top)[0][:-1])
        short, rims = WS.open_at(gmsh)
        assert short == [top] and rims == 0
        gmsh.model.removeEntities([(3, v) for _d, v in gmsh.model.getEntities(3)])
        gmsh.model.removeEntities([(2, top)])
        short, rims = WS.open_at(gmsh)
        assert not short and rims > 0
    finally:
        gmsh.finalize()


def test_a_script_that_fails_leaves_the_place_to_try_again(tmp_path, monkeypatch):
    s = _session(tmp_path, monkeypatch)
    s._t_fix_spot({**SAID, "how": "script", "faces": ["F1"], "code": "1/0", "why": "x"}, None) if picture_jail.available()[0] \
        else s._t_fix_spot({**SAID, "how": "size", "faces": ["F1"], "size_mm": 1, "why": "x"}, None)
    first = {**s.s["controls"][0], "how": "script"}
    b2 = tmp_path / "builds" / "b2"
    b2.mkdir()
    CW.fix_stopped(b2, [first], "ZeroDivisionError")
    s.s["builds"]["b2"] = {"ok": False, "controls": list(s.s["controls"])}
    assert "ZeroDivisionError" in s._spot_of("b2")["your_last_fix_stopped"]
    s._t_fix_spot({**SAID, "how": "size", "faces": ["F1"], "size_mm": 1, "why": "x"}, None)
    assert [(c["how"], c["base"]) for c in s.s["controls"]] == [("remesh", "b1")]


def test_a_kept_wall_serves_a_build_that_changes_only_its_layers():
    fix = {"id": "C1", "op": "fix_wall", "how": "remesh"}
    assert CW._same_but_last([], [fix, {"id": "C2", "op": "layers", "count": 3}], fix)
    assert not CW._same_but_last([], [fix, {"id": "C2", "op": "size", "size_mm": 3}], fix)


def test_the_walls_own_face_numbers_are_taken_as_they_are(stopped):
    ws, _rc, rec, faces = stopped
    own = [p["wall_face"] for p in rec["spot"]["places"]]
    assert sorted(own) == sorted(f"W{f}" for f in faces)
    rc, rec = _surface(ws, {**SPEC, WS.RESUMED: True, WS.FIXES: [{"id": "C1", "faces": own[:1], "mesher": "delaunay"}]})
    assert rc == 0 and rec["fixes"][0]["done"], rec


def test_a_fix_gmsh_stops_on_leaves_the_wall_as_it_was(stopped, monkeypatch):
    from meshpipeline.engineer import surface_cross
    ws, _rc, rec, faces = stopped
    before = WS.load(ws)

    def stops(gmsh, ents):
        gmsh.model.mesh.clear(ents)
        raise Exception("The 1D mesh seems not to be forming a closed loop")
    monkeypatch.setattr(surface_cross, "again", stops)
    rc, rec = _surface(ws, {**SPEC, WS.RESUMED: True, WS.FIXES: [{"id": "C1", "faces": [f"W{faces[0]}"],
                                                                 "mesher": "delaunay"}]})
    assert rc != 0 and rec["spot"]["count"] == 2 and "closed loop" in rec["spot"]["after_your_fix"][0], rec
    assert len(WS.load(ws)["conn"]) == len(before["conn"])


def test_a_loop_that_moves_without_getting_anywhere_is_stopped_by_count(monkeypatch):
    """The clean-up ticks on every move: only its list getting shorter is progress."""
    from meshpipeline.cad.alpha_wrap import watched as WA
    loop = WA.Loop("the gate", every=256)
    loop.begin("Cleaning", "left", 100)
    assert not any(loop.tick() or loop.round_and_round(n) for n in range(100, 0, -1))
    loop.begin("Cleaning", "left", 100)
    turns = 0
    while not (loop.tick() or loop.round_and_round(100 + turns % 2)):
        turns += 1
        assert turns < 50_000
    assert turns == 100 and "none away" in loop.rounds[0]


def test_the_wrap_says_its_step_and_its_count(tmp_path, monkeypatch):
    from meshpipeline.cad.alpha_wrap import watched as WA
    from meshpipeline.contracts import narration as N
    from meshpipeline.engines.mesher_stage import read_stage
    monkeypatch.setattr(WA, "NOTE_IN", [tmp_path])
    WA.doing("Cleaning up the wall's thin triangles", 12_400, "left")
    got = read_stage(tmp_path)
    assert got["n"] == 12_400 and N.plain(got["words"]) == "Cleaning up the wall's thin triangles"
    assert N.still_words(got["words"], 840, left="12,400 left").endswith("14 min · 12,400 left")


def test_opus_picks_the_next_wrap_size_code_does_not(tmp_path, monkeypatch):
    from meshpipeline.engines.bodyfit import wrapped_run as WRP
    calls: list = []

    def stage(ws, name, **kw):
        calls.append(name)
        return 1, {"wrap": {"refused": "the wrap stage made no progress for 10 minutes", "alpha_mm": 1.0}}
    (tmp_path / "bodyfit_spec.json").write_text("{}")
    record: dict = {}
    WRP.wrap(tmp_path, {"wrap": {"chosen": "x", "reason": "join"}}, record, stage=stage, threads=1, log_lines=[])
    assert calls == ["wrap"] and "no progress" in record["wrap"]["refused"]
    (tmp_path / "mesh_stage.json").write_text(json.dumps({"key": "wrap", "words": "Cleaning", "n": 70, "unit": "left"}))
    stop = WS.no_wrap(tmp_path, "no progress", {"alpha_mm": 1.0, "diag_mm": 1000.0,
                                                "crossed_with_features": [[1, 2, 3]]})
    assert stop["wrap_tried_mm"] == 1.0 and not CW.ways(stop)["wrap"].cannot and "being wrapped" in CW.ways(stop)["size"].cannot
    assert stop["stopped_while"] == "Cleaning 70 left" and stop["places"][0]["at_mm"] == [1, 2, 3]
    # a wrap of any size runs, also one coarser than code goes by itself: it was refused after the size code stops at
    most = CW.ways(WS.no_wrap(tmp_path, "x", {"alpha_mm": 24.0, "diag_mm": 1000.0}))
    assert not most["wrap"].cannot and not most["script"].cannot
    assert "wrap_tried_mm" in WS.no_wrap(tmp_path, "x", {}), "and one that left no size is still a stop of the wrap"


def test_the_waiting_line_says_the_step_and_what_is_left():
    """The user's line through the run's own relay: the step's words with its count, never only "Still wrapping"."""
    import asyncio

    from meshpipeline.contracts import mesh_progress as MP
    said: list = []

    class Pub:
        async def amesh_stage(self, *a, **k):
            pass

        async def anarrate(self, kind, words, **k):
            said.append((words, k.get("n")))

    async def go():
        sink = MP.publishing_sink(Pub(), asyncio.get_running_loop(), op_prefix="t")
        for n in (20_000, 12_400):
            sink({"key": "wrap", "words": "Taking out the wall's needlessly small edges", "n": n, "unit": "left"})
        sink({"beat": True})
        await asyncio.sleep(0.05)
    asyncio.run(go())
    assert [n for _w, n in said[:2]] == [20_000, 12_400]
    assert said[-1][0] == "Still taking out the wall's needlessly small edges · 1 min · 12,400 left"


def test_a_fix_silent_for_as_long_as_the_whole_wall_took_is_stopped(tmp_path):
    from meshpipeline.engines import progress_watch as PW
    from meshpipeline.engines.bodyfit import plan as P
    from meshpipeline.engines.bodyfit import runner as R

    def window(**spec):
        (tmp_path / P.SPEC_FILE).write_text(json.dumps(spec))
        return R._fix_window(tmp_path)
    assert window(**{WS.RESUMED: True, WS.WHOLE_S: 1532.0}) == 1532.0
    assert window(**{WS.RESUMED: True, WS.WHOLE_S: 8.0}) == PW.FLOOR_S      # never under the shortest measured window
    assert window(**{WS.WHOLE_S: 1532.0}) is None and window(**{WS.RESUMED: True}) is None
    case = tmp_path / "case"
    case.mkdir()
    (case / "bodyfit_surface.json").write_text(json.dumps({"seconds": 12.0}))
    (case / "bodyfit_spec.json").write_text(json.dumps({WS.WHOLE_S: 1532.0}))
    assert CW._whole_seconds(case) == 1532.0                               # a fix of a fix keeps the whole wall's own


def test_a_remesh_that_got_stuck_leaves_the_kept_wall_and_its_place(tmp_path, monkeypatch):
    s = _session(tmp_path, monkeypatch)
    s._t_fix_spot({**SAID, "how": "size", "faces": ["F1"], "size_mm": 1, "why": "x"}, None)
    b2 = tmp_path / "builds" / "b2"
    b2.mkdir()
    CW.fix_stopped(b2, s.s["controls"], "no progress for 26 minutes", how="remesh")
    s.s["builds"]["b2"] = {"ok": False}
    assert "26 minutes" in s._spot_of("b2")["your_last_fix_stopped"]
    s._t_fix_spot({**SAID, "how": "again", "faces": ["F1"], "by": "meshadapt", "why": "x"}, None)
    assert [(c["mesher"], c["base"]) for c in s.s["controls"]] == [("meshadapt", "b1")]


def test_a_stop_past_the_wall_is_not_fixed_as_a_wall(tmp_path, monkeypatch):
    s = _session(tmp_path, monkeypatch, stage="layers")
    assert s._t_fix_spot({**SAID, "how": "size", "faces": ["F1"], "size_mm": 1, "why": "x"}, None)["refused"]
    got = s._t_fix_spot({**SAID, "how": "wrap", "why": "the slots do not matter"}, None)       # (a wrap starts the wall anew)
    assert got["set"] and not s.s["controls"][0].get("base") and not s.t["spot_next"]


def _plate(tmp_path, size=10000.0):
    """A 10 m plate of two faces, 5 m each, as the scene Opus reads."""
    X = np.array([[0, 0, 0], [size / 2, 0, 0], [size, 0, 0], [0, 50, 0], [size / 2, 50, 0], [size, 50, 0]], float)
    T, F = [], []
    for a, b, c, d, f in ((0, 1, 3, 4, 1), (1, 2, 4, 5, 2)):
        n = 200
        i = len(X)
        x = np.linspace(X[a][0], X[b][0], n + 1)
        X = np.vstack([X, [[v, y, 0] for y in (0, 50) for v in x]])
        for k in range(n):
            T += [[i + k, i + k + 1, i + n + 1 + k], [i + k + 1, i + n + 2 + k, i + n + 1 + k]]
            F += [f, f]
    (tmp_path / "scene").mkdir()
    np.savez(tmp_path / "scene" / "scene.npz", X=X, T=np.array(T), F=np.array(F))
    (tmp_path / "scene" / "scene.json").write_text(json.dumps({"parts": [{"id": "P1", "faces": ["F1", "F2"]}]}))
    out = tmp_path / "builds" / "b1"
    out.mkdir(parents=True)
    return out


def test_a_place_off_a_big_part_names_no_face_and_says_how_far(tmp_path):
    out = _plate(tmp_path)
    told = CW.tell(tmp_path, out, WS.spot("folded", "x", WS.of_points([[1000, 25, 0.2], [9000, 25, 150.0]])))
    on, off = told["places"]
    assert on["faces"] == ["F1"] and "off_the_part_mm" not in on
    assert off["faces"] == [] and off["off_the_part_mm"] == 150.0       # (150 mm is under 2% of 10 m)


def test_every_place_counts_and_every_face_is_named_though_few_are_told(tmp_path):
    out = _plate(tmp_path)
    pts = [[x, 25, 0] for x in np.linspace(100, 4900, 300)] + [[9000, 25, 0]]
    told = CW.tell(tmp_path, out, WS.spot("crossing", "x", WS.of_points(pts)))
    assert len(told["places"]) == len(told["all_mm"]) == 301 and told["faces"] == ["F1", "F2"]
    read = FX.told(told, CW.step(told), CW.ways(told))
    assert read["places_in_all"] == 301 and len(read["places"]) < 20 and sum(p["how_many"] for p in read["places"]) > 150


def test_a_finer_face_grows_back_at_the_walls_own_rate(monkeypatch):
    import gmsh
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 10, 10, 10)
        gmsh.model.occ.synchronize()
        said = []
        monkeypatch.setattr(gmsh.model.mesh.field, "setString", lambda *a: said.append(a[-1]))
        WS._near(gmsh, [1], 0.5, 0.17)
        assert said[0].startswith("0.5 + 0.17 * F")
    finally:
        gmsh.finalize()


def test_the_stitching_stops_when_wider_cuts_leave_no_less_to_mend(monkeypatch):
    from meshpipeline.cad.alpha_wrap import graft as GR
    from meshpipeline.cad.alpha_wrap import mend as MD
    from meshpipeline.cad.alpha_wrap import watched as WA
    n = 60                                                  # n places far apart, one of them mended a try: never all
    P = np.vstack([np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], float) + [10 * i, 0, 0] for i in range(n)])
    T = np.arange(3 * n).reshape(-1, 3)
    tries, said = [], []

    def bad(W, F):
        tries.append(1)                                     # (a different place crosses each time, always one)
        return np.arange(n) if len(tries) == 1 else np.array([len(tries) % n])
    monkeypatch.setattr(GR, "_bad", bad)
    monkeypatch.setattr(GR, "_assemble", lambda We, Fe, *a: ((We, Fe, None, np.zeros((n, 2), int)), None, None))
    monkeypatch.setattr(MD, "_ring", lambda F, pts: pts)
    monkeypatch.setattr(WA, "doing", lambda *a: said.append(a[1:]))
    _W, _F, rec = GR.graft(P, T, P, T)
    assert not rec["passes"] and rec["no_progress"] == {"tries": len(GR.GRAFT_RINGS), "left": 1}
    assert len(rec["tries"]) == len(GR.GRAFT_RINGS) + 1 and said[0] == (n, GR.CROSSED) and said[-1] == (1, GR.CROSSED)


def test_a_join_that_loses_a_solid_says_which_and_where():
    gmsh = pytest.importorskip("gmsh")
    from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ = gmsh.model.occ
        for x in (0.0, 10.0, 30.0):
            occ.addBox(x, 0, 0, 10, 10, 10)
        occ.synchronize()
        lost = BM.solids_outside(gmsh, [0, 0, 0], [20, 10, 10], 0.1)
    finally:
        gmsh.finalize()
    assert len(lost) == 1 and lost[0]["at_mm"] == [35.0, 5.0, 5.0] and lost[0]["reaches_out_mm"] == pytest.approx(20)
    assert len(lost[0]["on_mm"]) == 6 and all(30 <= q[0] <= 40 for q in lost[0]["on_mm"])


def test_a_join_is_judged_by_points_on_the_solids_not_by_a_box_the_files_tolerance_widened():
    from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
    on = np.array([[0, 0, 0], [100, 100, 100]], float)
    ref = {"lo": [-9] * 3, "hi": [109] * 3, "volume": 1e6, "largest": 9e5, "points": on}      # (widened by 9)
    got = {"lo": [0] * 3, "hi": [100] * 3, "volume": 1e6, "largest": 1e6, "points": on}
    assert BM.join_lost(ref, got) == ""
    assert "no longer spans the part" in BM.join_lost(ref, {**got, "hi": [100, 100, 60], "points": on * [1, 1, 0.6]})
    assert "no longer spans the part" in BM.join_lost(ref, {**got, "hi": [100, 100, 160], "points": on * [1, 1, 1.6]})


@pytest.mark.parametrize("stop", [
    {"why": "occ_failed", "words": "It could not be closed. Nothing was meshed.", "problem": {"users_to_settle": False}},
    {"why": "memory", "words": "It ran out of memory."},
    {"why": "leak", "words": "It leaks."},
    {"why": "two_fluids", "words": "Two spaces.", "problem": {"users_to_settle": True, "kind": "not_connected", "inlet": "in"}}])
def test_an_inside_with_no_fluid_stops_at_its_openings(tmp_path, stop):
    from meshpipeline.engineer.routes import hexcore_internal as HI
    from meshpipeline.engines.bodyfit import internal as I
    (tmp_path / I.STAGING_STOP).write_text(json.dumps(stop))
    (tmp_path / I.STAGING_FACT).write_text(json.dumps(
        {"openings": {"inlet": {"centroid": [0, 0, 0], "opening": {"centroid": [0.01, 0, 0.002]}}}}))
    got = HI.no_fluid_stop([tmp_path / "none", tmp_path])
    ways = CW.ways(got)
    assert got["kind"] == "no_fluid" and "Nothing was meshed" not in got["why"]
    assert not ways["script"].cannot and "no fluid could be made" in ways["size"].cannot
    assert not ways["wrap"].cannot and not ways["again"].cannot and ways["again"].by == ("staged_wall", "part_triangles")
    assert got["places"] == [{"at_mm": [10.0, 0.0, 2.0], "opening": "inlet"}]
    assert got.get("measured") == ({"inlet": "in"} if stop["why"] == "two_fluids" else None)
    (tmp_path / I.STAGING_STOP).write_text(json.dumps({"why": "overlap", "words": "2 bodies overlap.", "problem": {
        "kind": "overlap", "users_to_settle": True, "at_mm": [15.0, 0.0, -37.1]}}))
    assert HI.no_fluid_stop([tmp_path])["places"][0] == {"at_mm": [15.0, 0.0, -37.1]}


def test_the_faces_at_a_place_are_the_nearest_ones_of_the_whole_part():
    # triangles from hair to half the part long: what is found through the index is what measuring every triangle finds, and
    # the part is read once, however many places a wall that crosses itself has (1,983 on a real one)
    rng = np.random.default_rng(7)
    at, long = rng.uniform(0, 100, (3000, 3)), 10.0 ** rng.uniform(-2, 1.7, 3000)
    X = (at[:, None] + rng.normal(size=(3000, 3, 3)) * long[:, None, None]).reshape(-1, 3)
    T, F = np.arange(9000).reshape(-1, 3), np.arange(3000) // 5
    part, tri = CW._Part(X, T, F), X[T]
    P = np.vstack([rng.uniform(-20, 120, (150, 3)), tri[::60].mean(axis=1), X[::200]])
    for p in P:
        d = CW._to_triangles(p, tri)
        k = int(d.argmin())
        size = max(np.linalg.norm(tri[k][i] - tri[k][i - 1]) for i in range(3))
        want = {f"F{F[i]}" for i in np.flatnonzero(d <= d.min() * 1.0001 + 1e-9)} if d.min() <= size else set()
        on, away = part.faces_at([p])
        assert set(on) == want and away == pytest.approx(float(d.min()))
