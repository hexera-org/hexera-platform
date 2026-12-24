"""Curving that folds elements stops the build there, and only the curving is done again (engineer/curve_spot)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import numpy as np
import pytest
from tests.unit.engineer.recorded import SAID

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import cad_gap as GAP
from meshpipeline.engineer import controls as C
from meshpipeline.engineer import curve_spot as CURVE
from meshpipeline.engineer import filled as FILLED
from meshpipeline.engineer import spot as SPOT
from meshpipeline.engineer.mesh_facts import MeshFacts
from meshpipeline.engineer.routes.gmsh_fea import GmshFea
from meshpipeline.engineer.session import EngineerSession
from meshpipeline.sandbox import picture_jail

#: Opus asks for the stop where an element folds
ASKED = [{"id": "C1", "op": "elements", "kind": "tetrahedra", "order": 2, "folded": "stop"},
         {"id": "C2", "op": "size", "where": ["all"], "size_mm": 9.0},
         {"id": "C3", "op": "auto_refinement", "on": False}]


@pytest.fixture(scope="module")
def thin(tmp_path_factory):
    """A 1 mm wall round a 30 mm bore, asked in 9 mm elements: its edges bulge more than the wall is thick. A ball beside it."""
    import gmsh
    f = str(tmp_path_factory.mktemp("cad") / "thin.step")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ = gmsh.model.occ
        occ.cut([(3, occ.addCylinder(0, 0, 0, 100, 0, 0, 16))], [(3, occ.addCylinder(0, 0, 0, 100, 0, 0, 15))])
        occ.addSphere(50, 100, 0, 20)
        occ.synchronize()
        gmsh.write(f)
    finally:
        gmsh.finalize()
    return f


@pytest.fixture(scope="module")
def stopped(thin, tmp_path_factory):
    run = tmp_path_factory.mktemp("run")
    route = GmshFea(thin, threads=2)
    route.scene(run)
    return route, run, route.build(run, "b1", ASKED)


def _answer(run, base, **a):
    """Opus's answer as the session makes it a command."""
    raw = SPOT.read(run / "builds" / base)
    a = {"why": "x", **a}
    assert FX.wrong(a, CURVE.ways(raw)) == ""
    fix = CURVE.own(a, raw)
    assert FX.lost(a, fix) == "" and not CURVE.problems(fix)
    return {"id": f"C{base[1:]}9", **fix, "base": base}


def _nodes(run, build):
    with np.load(run / "builds" / build / FILLED.FILE) as z:
        return dict(zip(z["node_tags"].tolist(), map(tuple, z["xyz"].reshape(-1, 3).tolist()), strict=True))


def _corners(run, build):
    """Every corner of the built mesh, by its number."""
    import gmsh
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.open(str(run / "builds" / build / "mesh.msh"))
        tags, xyz, _ = gmsh.model.mesh.getNodes()
        at = dict(zip(tags.tolist(), map(tuple, xyz.reshape(-1, 3).tolist()), strict=True))
        tets = np.asarray(gmsh.model.mesh.getElementsByType(11)[1]).reshape(-1, 10)
        assert min(gmsh.model.mesh.getElementQualities(gmsh.model.mesh.getElementsByType(11)[0], "minSICN")) > 0
        return {n: at[n] for n in np.unique(tets[:, :4]).tolist()}
    finally:
        gmsh.finalize()


def test_nothing_said_the_folded_elements_alone_stay_straight_and_it_is_told(stopped):
    route, run, first = stopped
    r = route.build(run, "b30", [{k: v for k, v in ASKED[0].items() if k != "folded"}, *ASKED[1:]])
    assert r.ok and SPOT.read(run / "builds" / "b30") is None and not FILLED.kept(run / "builds" / "b30"), r
    told = json.loads((run / "builds" / "b30" / "mesh_facts.json").read_text())["kept_straight"]
    assert told["elements"] > 10 and told["off_the_cad_mm"] > 0 and set(told["in_each_part"]) == {"P1"}, told
    assert told["places"] and all(p["at_mm"] and p["faces"] and p["shape"] > 0 for p in told["places"]) and told["on_each_face"]
    assert _corners(run, "b30")
    # (the finished mesh's own check: those past the bar of every gap to the CAD are a miss with a place, the others are told)
    mesh = MeshFacts(run / "builds" / "b30" / "mesh_facts.json")
    s = EngineerSession.__new__(EngineerSession)
    s.t = {"lines": []}
    past = int((mesh.straight["KG"] > GAP.GAP_SHARE * mesh.straight["KH"]).sum())
    assert len(mesh.straight["KG"]) == told["elements"] and bool(s._straight_row(mesh)) == bool(past)
    # (none further off than counts: nothing is said of them; past it, how many, by how much and where)
    assert any("straight; " in n for n in r.notes) == bool(past), r.notes
    # (the wall's own equations and the ball's: each is as far off as told, at the place told)
    for at, off in zip(mesh.straight["KA"], mesh.straight["KG"], strict=True):
        round_ = np.hypot(*at[1:])
        assert off == pytest.approx(min(abs(round_ - 15), abs(round_ - 16), abs(np.linalg.norm(at - [50, 100, 0]) - 20)), abs=2e-3)
    for bar, n in ((1e-6, told["elements"]), (1e3, 0)):
        s.t = {"lines": [{"id": "gap", "measure": {"what": "gap_to_cad"}, "at_most": bar}]}
        rows = s._straight_row(mesh)
        assert [m["under_floor"] for m in rows] == ([n] if n else []), rows
        assert ("kept_straight" in s._numbers(mesh)) == bool(n)
        assert all(m["where"]["at_mm"] and m["where"]["touches"] and m["measured"] <= told["off_the_cad_mm"] for m in rows)
    facts, arrays = {}, {}
    CURVE.still_there(run / "builds" / "b30", np.load(run / "builds" / "b30" / "mesh_facts.npz")["KM"][1:], facts, arrays)
    assert facts["kept_straight"]["elements"] == told["elements"] - 1       # (a rework took one of them away)


@pytest.mark.parametrize("share", [0.25, 1e-4], ids=["within what counts", "past it"])
def test_the_build_speaks_of_straight_elements_only_where_one_is_further_off_than_counts(tmp_path, monkeypatch, share):
    import gmsh
    real = CURVE.SECOND.curve

    def folds_one(g):
        off = real(g)
        a, b, c, node = np.asarray(g.model.mesh.getElementsByType(9)[1], dtype=np.int64)[:4].tolist()
        g.model.mesh.setNode(node, [0.0, 0.0, 0.0], [])
        return off
    monkeypatch.setattr(CURVE.SECOND, "curve", folds_one)
    monkeypatch.setattr(GAP, "GAP_SHARE", share)
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.option.setNumber("Mesh.SecondOrderIncomplete", 1)
        gmsh.option.setNumber("Mesh.MeshSizeMax", 5.0)
        gmsh.model.occ.addSphere(0, 0, 0, 10)
        gmsh.model.occ.synchronize()
        gmsh.model.mesh.generate(3)
        result = {"notes": [], "applied": []}
        assert CURVE.run(gmsh, {"out": str(tmp_path)}, [], {}, result) > 0
    finally:
        gmsh.finalize()
    rows = result["kept_straight"]
    assert rows and all(np.linalg.norm(r["at_mm"]) + r["off_the_cad_mm"] == pytest.approx(10.0, abs=1e-3) for r in rows)
    if share == 0.25:
        assert result["notes"] == []
    else:
        far, (said,) = rows[0], result["notes"]
        assert f"{len(rows)} of " in said and f"{far['off_the_cad_mm']:.3g} mm at {far['at_mm']} mm" in said


def _edges_on_the_tube(run, build):
    """Off the finished mesh alone: how many edges round the tube's two walls have their middle on the wall, and how many have it
    in the middle of their two ends."""
    import gmsh
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.open(str(run / "builds" / build / "mesh.msh"))
        tags, xyz, _ = gmsh.model.mesh.getNodes()
        X = np.zeros((int(tags.max()) + 1, 3))
        X[tags.astype(int)] = xyz.reshape(-1, 3)
        T = np.asarray(gmsh.model.mesh.getElementsByType(9)[1], dtype=int).reshape(-1, 6)
    finally:
        gmsh.finalize()
    E = np.unique(np.concatenate([T[:, [0, 1, 3]], T[:, [1, 2, 4]], T[:, [2, 0, 5]]]), axis=0)
    a, b, m = X[E].transpose(1, 0, 2)
    ra, rb, rm = (np.hypot(x[:, 1], x[:, 2]) for x in (a, b, m))
    wall = np.where(np.abs(ra - 16) < 1e-6, 16.0, 15.0)
    bulge = wall - np.hypot(*(0.5 * (a + b))[:, 1:].T)
    on = (np.abs(ra - wall) < 1e-6) & (np.abs(rb - wall) < 1e-6) & (bulge > 0.05)
    assert on.any()
    middle = np.linalg.norm(m - 0.5 * (a + b), axis=1) < 1e-6
    return int((on & (np.abs(rm - wall) < 1e-6)).sum()), int((on & middle).sum()), int(on.sum())


def test_the_cards_line_for_it_is_what_is_built(stopped):
    """Changed on the card itself: with stop there was no mesh, with straight it is read off the finished one."""
    from tests import card_rows_built as LAB
    route, run, first = stopped
    scene = json.loads(next(run.rglob("scene.json")).read_text())
    plan = LAB.Plan([{k: v for k, v in c.items() if k != "id"} for c in ASKED], "gmsh", "", scene)
    assert plan.row("elements.folded")["value"] == "stop" and not first.ok and SPOT.read(run / "builds" / "b1")["kind"] == "folded"
    plan.change("elements.folded", "straight")
    assert plan.row("elements.folded")["value"] == "straight"
    r = route.build(run, "b31", plan.s["controls"])
    assert r.ok, r.error
    curved, straight, of = _edges_on_the_tube(run, "b31")
    assert straight and curved and curved + straight == of, (curved, straight, of)


@pytest.fixture
def ball(tmp_path):
    import gmsh
    gmsh.initialize(["-noenv"], interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.occ.addSphere(0, 0, 0, 10)
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 5)
    gmsh.model.mesh.generate(3)
    (tmp_path / "b1").mkdir()
    (tmp_path / "b2").mkdir()
    yield gmsh, tmp_path
    gmsh.finalize()


def _run(gmsh, out, controls, **job):
    result = {"applied": [], "notes": []}
    return CURVE.run(gmsh, {"out": str(out), **job}, controls, None, result), result


def test_a_curving_that_fails_is_the_stop_and_goes_on_from_the_kept_fill(ball, monkeypatch):
    gmsh, run = ball
    from meshpipeline.engineer import second_order as SECOND
    order = [{"id": "C1", "op": "elements", "kind": "tetrahedra", "order": 2}]

    def broken(_gmsh):
        raise Exception("Wrong number of nodes")
    monkeypatch.setattr(SECOND, "curve", broken)
    with pytest.raises(CURVE.Folded) as e:
        _run(gmsh, run / "b1", order)
    assert e.value.kind == "failed" and "Wrong number of nodes" in str(e.value) and FILLED.kept(run / "b1")
    SPOT.say(run / "b1", e.value, {})
    raw = SPOT.read(run / "b1")
    assert raw["stage"] == CURVE.STAGE and {"straight", "script"} <= set(CURVE.ways(raw)), raw
    # (the CAD's curves are not asked again: it goes on with straight edges)
    fix = {"id": "C9", "op": CURVE.OP, "how": "straight", "by": "all", "base": "b1"}
    worst, result = _run(gmsh, run / "b2", [*order, fix], curve_base=str(run / "b1"))
    assert worst > 0 and result["applied"][-1]["done"] and any("started with straight edges" in n for n in result["notes"]), result


def test_a_program_that_dies_in_the_curving_is_its_stop_too(ball, monkeypatch):
    gmsh, run = ball
    from meshpipeline.engineer import second_order as SECOND

    def killed(_gmsh):
        raise KeyboardInterrupt
    monkeypatch.setattr(SECOND, "curve", killed)
    with pytest.raises(KeyboardInterrupt):
        _run(gmsh, run / "b1", [])
    stop = FILLED.died(run / "b1", "segmentation fault")
    SPOT.say(run / "b1", stop, {})
    raw = SPOT.read(run / "b1")
    assert raw["kind"] == "crash" and raw["stage"] == CURVE.STAGE and raw["kind"] in CURVE.FAILED, raw


def test_a_curving_that_gives_no_curved_mesh_is_the_stop(ball, monkeypatch):
    gmsh, run = ball
    from meshpipeline.engineer import second_order as SECOND
    monkeypatch.setattr(SECOND, "curve", lambda _gmsh: {})
    with pytest.raises(CURVE.Folded) as e:
        _run(gmsh, run / "b1", [])
    assert e.value.kind == "empty" and "0 of the" in str(e.value) and FILLED.kept(run / "b1")


def test_the_build_stops_and_names_every_folded_element(stopped):
    route, run, r = stopped
    raw = SPOT.read(run / "builds" / "b1")
    assert not r.ok and "stopped at one spot" in r.error, r
    assert raw["stage"] == CURVE.STAGE and route.fixer_of(raw) is CURVE, raw
    assert raw["count"] == len(raw["places"]) == len(raw["at_mm"]) > 10
    assert raw["parts"] == ["P1"] and all(p["part"] == "P1" and p["shape"] <= 0 and p["faces"] and p["off_straight_mm"] > 0
                                          for p in raw["places"]), raw["places"][0]
    assert [p["shape"] for p in raw["places"]] == sorted(p["shape"] for p in raw["places"])
    assert raw["surface_kept"] and FILLED.kept(run / "builds" / "b1")


def test_opus_reads_the_facts_and_no_answer(stopped):
    _route, run, _r = stopped
    raw = SPOT.read(run / "builds" / "b1")
    told = FX.told(raw, CURVE.step(raw), CURVE.ways(raw), (), {n: s.ways(w) for n, (s, w) in FX.steps_before(CURVE, raw).items()})
    assert told["how_much"] == raw["count"] and told["places"][0]["at_mm"] == raw["places"][0]["at_mm"], "the worst is told first"
    assert str(told["places"][0]["shape"]).split(" to ")[0] == f"{raw['places'][0]['shape']:.4g}"
    assert told["kept"] == ["the surface", "the filled mesh of straight elements"]
    assert set(told["ways"]) == {"straight", "optimise", "script", "repair"}
    assert {"size", "script"} <= set(told["earlier_steps"]["filling the volume"]["ways"])
    assert not any(w in told["reason"].lower() for w in ("straight", "finer", "size", "optimis", "try", "should", "could"))


@pytest.fixture(scope="module")
def going_on(stopped):
    route, run, _r = stopped
    return route, run, route.build(run, "b2", [*ASKED, _answer(run, "b1", how="straight", by="these")])


def test_the_build_goes_on_from_the_kept_fill(going_on):
    _route, run, r = going_on
    assert r.ok, r
    log = (run / "builds" / "b2" / "build.log").read_text(errors="replace")
    assert "Meshing 2D" not in log and "Meshing 3D" not in log, "neither the surface nor the fill is made twice"
    kept, now = _nodes(run, "b1"), _corners(run, "b2")
    assert set(now) == set(kept) and all(np.allclose(now[n], kept[n], atol=1e-6) for n in kept)
    row = next(a for a in r.applied if a["op"] == CURVE.OP)
    assert row["done"] and "laid straight" in row["note"] and "0 after" in row["note"] and "volume changed: P1" in row["note"], row
    assert any("was kept" in n for n in r.notes) and not FILLED.kept(run / "builds" / "b2")
    assert "speed" not in json.loads((run / "builds" / "b2" / "result.json").read_text())


def test_a_fix_that_leaves_some_folded_stops_again_with_the_same_fill(stopped):
    route, run, _r = stopped
    first = SPOT.read(run / "builds" / "b1")
    one = _answer(run, "b1", how="straight", by="area", at_mm=[first["at_mm"][0]])
    r = route.build(run, "b3", [*ASKED, one])
    again = SPOT.read(run / "builds" / "b3")
    assert not r.ok and again["stage"] == CURVE.STAGE and 0 < again["count"] <= first["count"], again
    assert _nodes(run, "b3") == _nodes(run, "b1")
    r = route.build(run, "b4", [*ASKED, one, _answer(run, "b3", how="straight", by="these")])
    assert r.ok and [a["done"] for a in r.applied if a["op"] == CURVE.OP] == [True, True], r


@pytest.mark.skipif(not picture_jail.available()[0], reason="this machine cannot lock a script down")
def test_a_script_places_the_middle_nodes_and_is_held_to_the_same_check(stopped):
    route, run, _r = stopped
    code = ("T, M = ELEMENTS['tetrahedra'], EDGES['tetrahedra']\n"
            "MIDDLES = [[n, *p] for a, b, m in M for n, p in zip(T[:, m], (NODES[T[:, a]] + NODES[T[:, b]]) / 2)]\n")
    good = route.build(run, "b5", [*ASKED, _answer(run, "b1", how="script", code=code)])
    assert good.ok and "your script put" in next(a["note"] for a in good.applied if a["op"] == CURVE.OP), good
    poor = route.build(run, "b6", [*ASKED, _answer(run, "b1", how="script", code="n = int(np.flatnonzero(MIDDLE)[0])\nMIDDLES = [[n, *NODES[n]]]\n")])
    assert not poor.ok and SPOT.read(run / "builds" / "b6")["kind"] == "folded", poor
    broke = route.build(run, "b7", [*ASKED, _answer(run, "b1", how="script", code="1 / 0")])
    raw = SPOT.read(run / "builds" / "b7")
    assert not broke.ok and raw["kind"] == "fix" and raw["stage"] == CURVE.STAGE and "ZeroDivisionError" in raw["why"], raw


@pytest.mark.skipif(not picture_jail.available()[0], reason="this machine cannot lock a script down")
def test_a_script_may_only_look_and_can_measure_the_part(stopped):
    route, run, _r = stopped
    code = ("at = NODES[ELEMENTS['tetrahedra'][:, :4]].mean(axis=1)\nmid, thick = wall(at[:5])\n"
            "print('in the metal', int(inside(at).sum()), 'of', len(at), 'wall', float(np.nanmax(thick)))\n")
    looked = route.build(run, "b20", [*ASKED, _answer(run, "b1", how="script", code=code)])
    raw = SPOT.read(run / "builds" / "b20")
    assert not looked.ok and "counts as a look, not as a fix" in raw["why"] and "in the metal" in raw["why"], raw
    assert not any(w in raw["why"] for w in ("NameError", "ROWS", "did not work")), raw


@pytest.mark.parametrize("by", sorted(CURVE.PASSES))
def test_gmshs_own_passes_run_and_are_held_to_the_same_check(stopped, by):
    route, run, _r = stopped
    r = route.build(run, f"o_{by}", [*ASKED, _answer(run, "b1", how="optimise", by=by)])
    raw = SPOT.read(run / "builds" / f"o_{by}")
    if r.ok:
        assert "0 after" in next(a["note"] for a in r.applied if a["op"] == CURVE.OP)
    else:
        assert raw["stage"] == CURVE.STAGE and raw["count"] > 0 and _nodes(run, f"o_{by}") == _nodes(run, "b1"), raw


def test_an_answer_is_carried_out_as_given_or_refused(stopped):
    _route, run, _r = stopped
    raw = SPOT.read(run / "builds" / "b1")
    for bad in ({"how": "straight", "by": "area"}, {"how": "straight", "by": "all", "parts": ["P1"]}, {"how": "straight", "by": "area", "faces": ["X"]}):
        with pytest.raises(ValueError):
            CURVE.own({"why": "x", **bad}, raw)
    assert "by" in FX.wrong({"how": "straight"}, CURVE.ways(raw)) and "does not use" in FX.wrong({"how": "optimise", "by": "elastic", "size_mm": 2}, CURVE.ways(raw))
    round_ = CURVE.own({"how": "straight", "by": "area", "reach_mm": 3.0}, raw)
    assert round_["at_mm"] == raw["at_mm"] and round_["reach_mm"] == 3.0
    assert "fix_curving" in C.STEPS


def test_a_program_that_dies_in_a_fix_loses_nothing(stopped, monkeypatch):
    route, run, _r = stopped
    from meshpipeline.engineer.routes.base import BuildResult
    monkeypatch.setattr(GmshFea, "_build_once", lambda self, run_dir, bid, controls, **k: (
        (run_dir / "builds" / bid).mkdir(parents=True, exist_ok=True), BuildResult(build_id=bid, ok=False, seconds=0.1, error="killed"))[1])
    r = route.build(run, "b8", [*ASKED, _answer(run, "b1", how="straight", by="these")])
    raw = SPOT.read(run / "builds" / "b8")
    assert not r.ok and raw["kind"] == "fix" and raw["stage"] == CURVE.STAGE and "killed" in raw["why"]


# --------------------------------------------------------------------------------------- as the engineer's session drives it
class Opus:
    """The session's own build-and-fix steps on a bare session, with what Opus would say given here."""

    def __init__(self, cad, run, controls):
        self.s, self.route = EngineerSession.__new__(EngineerSession), GmshFea(cad, threads=2)
        self.route.scene(run)
        self.s.dir, self.s.routes, self.s.t, self.s.session_id = run, {"gmsh": self.route}, {"warnings": []}, "x"
        self.s.s = {"engine": "gmsh", "builds": {}, "controls": [dict(c) for c in controls], "next_control": 100, "purpose": "fea"}
        self.s.caps = SimpleNamespace(stall_s=600.0)
        self.s._checker = lambda: SimpleNamespace(review=lambda c: ([], []))

    def build(self, bid):
        controls = [dict(c) for c in self.s.s["controls"]]
        r = self.s._made(self.route, bid, controls)
        self.s._reaches_opus(self.route, bid, r, controls)
        self.s.s["builds"][bid] = {"ok": r.ok, "controls": controls, "error": r.error}
        return r

    def fix(self, **a):
        got = self.s._t_fix_spot({**SAID, "why": "x", **a}, None)
        assert got.get("next") == "build", got
        return self.s.s["controls"][-1]


@pytest.mark.skipif(not picture_jail.available()[0], reason="this machine cannot lock a script down")
def test_the_session_goes_on_from_the_stop_and_a_broken_fix_loses_nothing(thin, tmp_path):
    o = Opus(thin, tmp_path, ASKED)
    assert not o.build("b1").ok
    first = o.s._stop_told("b1")
    assert first["step"] == CURVE.NAME and first["how_much"] > 10 and first["places"][0]["faces"]
    o.fix(how="script", code="raise ValueError('mine')")
    assert not o.build("b2").ok
    now = o.s._stop_told("b2")
    assert all(now[k] == first[k] for k in ("step", "reason", "faces", "places", "kept")) and "mine" in now["your_last_fix_stopped"], now
    assert [c["id"] for c in o.s.s["controls"]] == ["C1", "C2", "C3"]
    assert o.fix(how="straight", by="these")["base"] == "b1"
    r = o.build("b3")
    assert r.ok and any("was kept" in n for n in r.notes), r


def test_a_tool_of_the_steps_before_goes_on_from_the_kept_surface(thin, tmp_path):
    o = Opus(thin, tmp_path, ASKED)
    assert not o.build("b1").ok
    faces = o.s._stop_told("b1")["faces"]
    c = o.fix(step="filling the volume", how="size", faces=faces, size_mm=3.0)
    assert c["op"] == SPOT.OP and c["base"] == "b1"
    r = o.build("b2")
    if not r.ok:                                    # (elements are folded at that size too: the stop is the curving's again)
        assert SPOT.read(tmp_path / "builds" / "b2")["stage"] == CURVE.STAGE, r
        o.fix(how="straight", by="these")
        r = o.build("b3")
        assert r.ok and any(a["op"] == SPOT.OP and "in the mesh kept" in a["note"] for a in r.applied), r
    assert any("was kept" in n for n in r.notes), r.notes


@pytest.mark.skipif(not picture_jail.available()[0], reason="this machine cannot lock a script down")
def test_a_mesh_opuss_script_made_is_curved_the_same_way_and_the_script_stays(thin, tmp_path):
    code = ("gmsh.option.setNumber('Mesh.MeshSizeFromCurvature', 0)\ngmsh.model.mesh.setSize(gmsh.model.getEntities(0), 7)\n"
            "gmsh.model.mesh.setSize(gmsh.model.getBoundary([(3, 2)], False, False, True), 4)\ngmsh.model.mesh.generate(3)\n")
    o = Opus(thin, tmp_path, [ASKED[0], {"id": "C4", "op": "script", "code": code}])
    r = o.build("b1")
    assert not r.ok and SPOT.read(tmp_path / "builds" / "b1")["stage"] == CURVE.STAGE, r
    o.fix(how="straight", by="these")
    assert [c["op"] for c in o.s.s["controls"]] == ["elements", "script", CURVE.OP]
    r = o.build("b2")
    assert r.ok and any(a["op"] == "script" and "in the mesh kept" in a["note"] for a in r.applied), r


def test_the_note_on_a_poor_shape_gives_it_before_and_after_the_curving_and_no_advice():
    from meshpipeline.engineer.routes import gmsh_fea as R
    said = R._curved_words(0.012, 0.012, " at (1, 2, 3) mm in P1")
    assert "0.012 with straight edges, before the curving, and 0.012 with the middle nodes on the part's faces" in said
    assert said.endswith("at (1, 2, 3) mm in P1") and not any(w in said for w in ("would", "straight_midsides", "set_", "left"))


def test_an_element_the_fill_left_flat_is_told_as_that_and_not_as_the_curvings(ball):
    """22 Dec: 3 of 52,564 elements lay flat in two faces before any curving, and the stop did not say so."""
    gmsh, run = ball
    mesh = gmsh.model.mesh
    tags, nodes = mesh.getElementsByType(4)
    a, b, c, d = np.asarray(nodes[:4], dtype=np.int64).tolist()
    mid = sum(mesh.getNode(n)[0] for n in (a, b, c)) / 3
    new = int(mesh.getMaxNodeTag()) + 1
    mesh.addNodes(3, 1, [new], mid)
    mesh.addElementsByType(1, 4, [int(max(tags)) + 1], [a, b, c, new])
    with pytest.raises(CURVE.Folded) as got:
        _run(gmsh, run / "b1", [{"id": "C1", "op": "elements", "kind": "tetrahedra", "order": 2}])
    assert "1 of them have no volume with straight edges either: the filled mesh holds them so, and curving it did not make that" in str(got.value)
    assert got.value.places[0]["folded_with_straight_edges"]
