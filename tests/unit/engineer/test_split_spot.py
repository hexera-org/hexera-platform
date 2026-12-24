# Responsibility: Verify that a split into hexahedra that fails stops the build there with every place and every way, that after
#   Opus's fix neither the surface nor the fill is made again, and that nothing else is tried in its place.
# Boundaries: real builds of the route in this process (its child's own code), the failure put in for real: a tetrahedron of the
#   fill turned inside out, gmsh refusing a step, a mesher that dies.
# Collaborates with: meshpipeline.engineer.split_spot, split_hex, filled, routes.gmsh_fea.
from __future__ import annotations

import importlib.util
import json

import numpy as np
import pytest
from tests.unit.engineer.recorded import SAID

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.contracts import stop_places as PLACES
from meshpipeline.engineer import filled as FILLED
from meshpipeline.engineer import gmsh_prep, split_hex, split_spot
from meshpipeline.engineer import spot as SPOT
from meshpipeline.engineer.routes import gmsh_fea as GF
from meshpipeline.sandbox import picture_jail

pytestmark = pytest.mark.skipif(not importlib.util.find_spec("gmsh"), reason="gmsh")
jailed = pytest.mark.skipif(not picture_jail.available()[0], reason="this machine cannot lock a script down")

ASK = [{"id": "C1", "op": "elements", "kind": "hexahedra_by_splitting", "order": 1},
       {"id": "C2", "op": "size", "where": ["all"], "size_mm": 4.0}]
#: every node inside a part that is near a place, to the middle of the nodes it is joined to
MEND = """
conn = gmsh.model.mesh.getElementsByType(4)[1].reshape(-1, 4)
for v in [t for d, t in gmsh.model.getEntities(3)]:
    tags, xyz, _ = gmsh.model.mesh.getNodes(3, v)
    d = np.linalg.norm(xyz.reshape(-1, 3)[:, None] - PLACES[None], axis=2).min(axis=1)
    for n in tags[d < 12.0]:
        near = np.setdiff1d(conn[(conn == n).any(axis=1)], [n])
        gmsh.model.mesh.setNode(int(n), np.mean([gmsh.model.mesh.getNode(int(m))[0] for m in near], axis=0).tolist(), [])
print('mended', len(PLACES))
"""
#: one node far from every place moved by a hair: a change that mends nothing
NUDGE = """
tags, xyz, _ = gmsh.model.mesh.getNodes(3, gmsh.model.getEntities(3)[0][1])
at = xyz.reshape(-1, 3)
i = int(np.linalg.norm(at[:, None] - PLACES[None], axis=2).min(axis=1).argmax())
gmsh.model.mesh.setNode(int(tags[i]), (at[i] + 1e-3).tolist(), [])
"""


@pytest.fixture(scope="module")
def block(tmp_path_factory):
    """A thick block with a hole through it: its fill has nodes inside."""
    import gmsh
    f = str(tmp_path_factory.mktemp("cad") / "block.step")
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ = gmsh.model.occ
        occ.cut([(3, occ.addBox(0, 0, 0, 60, 40, 40))], [(3, occ.addCylinder(20, 20, -1, 0, 0, 42, 8))])
        occ.synchronize()
        gmsh.write(f)
    finally:
        gmsh.finalize()
    return f


@pytest.fixture
def lab(block, tmp_path, monkeypatch):
    """The route with its child run here, and a count of the surfaces and the fills it makes. `turned`: a tetrahedron of the next
    fill comes out inside out."""
    class Lab:
        made: dict[str, int] = {}
        turned = False
        dies = False
        run = tmp_path / "run"
        route = GF.GmshFea(block, 1.0, threads=1)

        def build(self, bid, controls):
            self.made = {"surface": 0, "fill": 0}
            return self.route.build(self.run, bid, controls)

        def stop(self, bid):
            return SPOT.read(self.run / "builds" / bid)

    one = Lab()
    one.route.scene(one.run)
    surface, fill = gmsh_prep.make_surface, gmsh_prep.generate_volumes

    def make_surface(gmsh):
        one.made["surface"] += 1
        surface(gmsh)

    def generate_volumes(gmsh):
        one.made["fill"] += 1
        fill(gmsh)
        if one.turned:
            _turn_one(gmsh)

    def child(_module, args, **_k):
        job = json.loads(open(args[1], encoding="utf-8").read())
        GF._build(job)
        if one.dies:                # (as after a signal: no result, no last word)
            (one.run / "builds" / job["out"].replace("\\", "/").rsplit("/", 1)[-1] / "result.json").unlink()
            return -11, 1.0, "the last line of its log"
        return 0, 1.0, ""
    monkeypatch.setattr(gmsh_prep, "make_surface", make_surface)
    monkeypatch.setattr(gmsh_prep, "generate_volumes", generate_volumes)
    monkeypatch.setattr(GF, "run_child", child)
    return one


def _turn_one(gmsh) -> None:
    """One node inside the part pushed through the far side of one of its tetrahedra."""
    v = gmsh.model.getEntities(3)[0][1]
    tags, xyz, _u = gmsh.model.mesh.getNodes(3, v)
    n = int(tags[len(tags) // 2])
    conn = np.asarray(gmsh.model.mesh.getElementsByType(4, v)[1]).reshape(-1, 4)
    row = conn[(conn == n).any(axis=1)][0]
    p = np.asarray(gmsh.model.mesh.getNode(n)[0])
    far = np.mean([gmsh.model.mesh.getNode(int(m))[0] for m in row if m != n], axis=0)
    gmsh.model.mesh.setNode(n, (far + 0.3 * (far - p)).tolist(), [])


def _fill_of(folder):
    with np.load(folder / FILLED.FILE, allow_pickle=False) as z:
        skin = z["node_start"][int((z["entities"][:, 0] < 3).sum())]        # (points, curves and faces come first)
        return z["xyz"].reshape(-1, 3)[:skin], sum(int(b[5] - b[4]) for b in z["blocks"] if b[1] == 4)


def test_the_build_stops_at_the_split_with_every_place_and_every_way(lab):
    lab.turned = True
    r = lab.build("b1", ASK)
    at = lab.stop("b1")
    assert not r.ok and "stopped at one spot" in r.error and "inside out" in r.error, r.error
    assert at["kind"] == "split" and at["stage"] == split_spot.STAGE and at["count"] == len(at["places"]) >= 1
    assert at["surface_kept"] and at["filled_kept"] and FILLED.kept(lab.run / "builds" / "b1")
    assert all(p["part"] == "P1" and p["volume_mm3"] <= 0 and p["tetrahedron"] > 0 and len(p["at_mm"]) == 3 for p in at["places"])
    step = lab.route.fixer_of(at)
    assert step is split_spot
    told = FX.told(at, step.step(at), step.ways(at), (), {n: s.ways(raw) for n, (s, raw) in FX.steps_before(step, at).items()})
    assert told["step"] == split_spot.STAGE and told["kept"] == ["the surface", "the filled mesh, straight tetrahedra"]
    assert told["places"] == PLACES.told(at["places"])[0] and "script" in told["ways"] and "repair" in told["ways"]
    # (no other split makes a flat tetrahedron good: said in facts, never left out)
    assert "no valid hexahedra" in told["ways_not_now"]["again"]
    before = {h for w in told["earlier_steps"].values() for h in w["ways"]}
    assert {"size", "again", "script"} <= before, told["earlier_steps"]
    # (what stopped is said, never what to do about it)
    assert not [w for w in ("try", "should", "finer size", "set_", "instead") if w in at["why"]], at["why"]


@jailed
def test_after_the_script_only_the_split_is_done_again(lab, monkeypatch):
    lab.turned = True
    lab.build("b1", ASK)
    assert lab.made == {"surface": 1, "fill": 1}
    skin, tets = _fill_of(lab.run / "builds" / "b1")
    split, begun = split_hex.split, []

    def watched(gmsh, floor, by=""):
        begun.append((np.asarray(gmsh.model.mesh.getNodes()[1]).reshape(-1, 3), len(gmsh.model.mesh.getElementsByType(4)[0])))
        return split(gmsh, floor, by)
    monkeypatch.setattr(split_hex, "split", watched)
    r = lab.build("b2", [*ASK, {"id": "C3", "op": "fix_split", "how": "script", "code": MEND, "base": "b1", "note": "x"}])
    assert r.ok, r.error
    assert lab.made == {"surface": 0, "fill": 0}, "neither the surface nor the fill is made again"
    # the split begins from the very nodes of the surface that was kept, and from its tetrahedra: each becomes four hexahedra
    (nodes, given), = begun
    from scipy.spatial import cKDTree
    assert len(skin) > 100 and cKDTree(nodes).query(skin)[0].max() == 0.0 and given == tets
    assert r.elements == 4 * tets
    assert any("only the split into hexahedra was done again" in n for n in r.notes), r.notes
    row = next(a for a in r.applied if a["op"] == "fix_split")
    assert row["done"] and "mended" in row["note"]
    assert not FILLED.kept(lab.run / "builds" / "b2")    # (kept for a stop only)


@jailed
def test_a_script_that_fails_or_folds_hexahedra_changes_nothing_and_says_why(lab):
    lab.turned = True
    lab.build("b1", ASK)
    fix = {"id": "C3", "op": "fix_split", "how": "script", "base": "b1", "note": "x"}
    r = lab.build("b2", [*ASK, {**fix, "code": "raise ValueError('not here')"}])
    at = lab.stop("b2")
    assert not r.ok and at["kind"] == "fix" and "not here" in at["why"] and at["stage"] == split_spot.STAGE
    # its own hexahedra are held to the split's own check
    r = lab.build("b3", [*ASK, {**fix, "code": "gmsh.option.setNumber('Mesh.SubdivisionAlgorithm', 2)\ngmsh.model.mesh.refine()"}])
    assert not r.ok and "hexahedra are folded (" in lab.stop("b3")["why"], lab.stop("b3")["why"]
    assert lab.stop("b3")["count"] == len(lab.stop("b3")["places"]) == len(lab.stop("b3")["at_mm"]) > 0
    assert lab.made == {"surface": 0, "fill": 0}
    # a script that only read the mesh is told as that, with all it printed, and never as a fix that failed
    look = "x = np.asarray(PLACES)\nprint('in the metal', inside(x + 1e-3).tolist(), len(gmsh.model.getEntities(3)))"
    r = lab.build("b4", [*ASK, {**fix, "code": look}])
    at = lab.stop("b4")
    assert not r.ok and at["kind"] == "fix" and at["filled_kept"] and "counts as a look" in at["why"], at["why"]
    assert "did not work" not in at["why"] and "in the metal [" in at["why"], at["why"]
    # a mesh still bad is a stop of its own, with what the script left kept
    r = lab.build("b5", [*ASK, {**fix, "code": NUDGE}])
    at = lab.stop("b5")
    assert not r.ok and at["kind"] == "split" and at["places"] == lab.stop("b1")["places"] and at["filled_kept"]


@jailed
def test_a_scripts_own_hexahedra_are_taken_as_they_are(lab):
    lab.turned = True
    lab.build("b1", ASK)
    code = MEND + "gmsh.option.setNumber('Mesh.SecondOrderLinear', 1)\ngmsh.option.setNumber('Mesh.SubdivisionAlgorithm', 2)\ngmsh.model.mesh.refine()"
    r = lab.build("b2", [*ASK, {"id": "C3", "op": "fix_split", "how": "script", "code": code, "base": "b1", "note": "x"}])
    if not r.ok:                                        # (gmsh's own split folds some at a hole: then they are named, never hidden)
        assert "hexahedra are folded (" in r.error, r.error
        return
    assert "hexahedra by the script" in next(a for a in r.applied if a["op"] == "fix_split")["note"]


def test_a_tool_of_the_steps_before_starts_from_the_surface(lab):
    from meshpipeline.engineer.session import EngineerSession
    lab.turned = True
    lab.build("b1", ASK)
    s = EngineerSession(lab.run, purpose="fea", routes={"gmsh": lab.route}, engineer=None, checker=None)
    s.s.update(engine="gmsh", builds={"b1": {"ok": False, "engine": "gmsh"}}, controls=[dict(c) for c in ASK])
    s.t = {"warnings": []}
    surface = SPOT.step({"faces": ["F1"]})
    got = s._t_fix_spot({**SAID, "how": "size", "step": surface, "faces": ["F1"], "size_mm": 3.0, "why": "x"}, None) \
        if surface in FX.steps_before(split_spot, lab.stop("b1")) else \
        s._t_fix_spot({**SAID, "how": "size", "step": "filling the volume", "faces": ["F1"], "size_mm": 3.0, "why": "x"}, None)
    assert got.get("next") == "build", got
    lab.turned = False
    r = lab.build("b2", s.s["controls"])
    assert r.ok, r.error
    assert lab.made == {"surface": 0, "fill": 1}, "the surface was kept but for the face, and filled once"


@jailed
def test_the_session_sets_the_script_and_never_the_same_one_twice(lab):
    from meshpipeline.engineer.session import EngineerSession
    lab.turned = True
    lab.build("b1", ASK)
    s = EngineerSession(lab.run, purpose="fea", routes={"gmsh": lab.route}, engineer=None, checker=None)
    s.s.update(engine="gmsh", builds={"b1": {"ok": False, "engine": "gmsh"}}, controls=[dict(c) for c in ASK])
    s.t = {"warnings": []}
    got = s._t_fix_spot({**SAID, "how": "script", "code": MEND, "why": "the node is put back"}, None)
    assert got.get("next") == "build", got
    assert s.s["controls"][-1]["op"] == "fix_split" and s.s["controls"][-1]["base"] == "b1"
    lab.turned = False
    r = lab.build("b2", s.s["controls"])
    assert r.ok and lab.made == {"surface": 0, "fill": 0}, r.error


def test_a_failure_that_knows_no_place_is_told_so_and_nothing_else_is_tried(lab, monkeypatch):
    monkeypatch.setattr(split_hex, "_split", lambda *a: (_ for _ in ()).throw(RuntimeError("out of memory in the split")))
    r = lab.build("b1", ASK)
    at = lab.stop("b1")
    assert not r.ok and "out of memory in the split" in at["why"] and at["kind"] == "split" and at["filled_kept"]
    told = FX.told(at, split_spot.step(at), split_spot.ways(at))
    assert told["place"] == "none is known" and "script" in told["ways"] and "again" in told["ways"]
    assert lab.made == {"surface": 1, "fill": 1}


@pytest.mark.parametrize("by", split_hex.BY)
def test_another_way_to_split_is_opuss_choice_and_only_the_split_is_made(lab, monkeypatch, by):
    """gmsh gives no nearest point of the CAD (a curve it cannot project on): our split cannot go on, another way can."""
    from meshpipeline.engineer.session import EngineerSession
    real = split_hex._split
    monkeypatch.setattr(split_hex, "_split", lambda gmsh, floor, by="": real(gmsh, floor, by) if by else _refuse())
    lab.build("b1", ASK)
    _skin, tets = _fill_of(lab.run / "builds" / "b1")
    s = EngineerSession(lab.run, purpose="fea", routes={"gmsh": lab.route}, engineer=None, checker=None)
    s.s.update(engine="gmsh", builds={"b1": {"ok": False, "engine": "gmsh"}}, controls=[dict(c) for c in ASK])
    s.t = {"warnings": []}
    assert "here one of" in s._t_fix_spot({**SAID, "how": "again", "by": "netgen", "why": "x"}, None)["refused"]
    got = s._t_fix_spot({**SAID, "how": "again", "by": by, "why": "x"}, None)
    assert got.get("next") == "build" and s.s["controls"][-1]["op"] == "fix_split", got
    r = lab.build("b2", s.s["controls"])
    assert lab.made == {"surface": 0, "fill": 0}
    note = [a for a in r.applied if a["op"] == "fix_split"]
    assert len(note) == 1
    if r.ok:
        assert note[0]["done"] and r.elements == 4 * tets
        assert ("off the CAD" if by == "straight" else "gmsh's own split") in note[0]["note"], note
        assert any(note[0]["note"] in n for n in r.notes), r.notes
    else:           # (gmsh's own split folds some round the hole: a stop like any other, never let through)
        at = lab.stop("b2")
        assert by == "gmsh" and at["kind"] == "split" and at["filled_kept"] and not note[0]["done"], at
        assert all(p["scaled_jacobian"] <= 0 and p["tetrahedron"] > 0 for p in at["places"])


def test_a_sharp_tip_the_mesh_does_not_reach_is_told_once_by_the_build_that_goes_on_too(lab, monkeypatch):
    from meshpipeline.engineer import surface_tips as TIPS
    monkeypatch.setattr(TIPS, "lost_tips", lambda _gmsh, _skin=None: [{"point": 1, "node": 1, "at": np.zeros(3), "faces": [1, 2], "long": 0.5}])
    monkeypatch.setattr(TIPS, "make_tips", lambda _gmsh: 0)
    real = split_hex._split
    monkeypatch.setattr(split_hex, "_split", lambda gmsh, floor, by="": real(gmsh, floor, by) if by else _refuse())
    lab.build("b1", ASK)
    assert len(lab.stop("b1")["lost_tips"]) == 1
    r = lab.build("b2", [*ASK, {"id": "C3", "op": "fix_split", "how": "again", "by": "straight", "base": "b1", "note": "x"}])
    assert r.ok and lab.made == {"surface": 0, "fill": 0}, r.error
    assert sum("sharp tip" in n for n in r.notes) == 1, r.notes
    assert len(json.loads((lab.run / "builds" / "b2" / "mesh_facts.json").read_text())["lost_tips"]) == 1


def _refuse():
    raise RuntimeError("curve is null in projection")


@jailed
def test_a_script_for_one_fill_is_not_run_on_another(lab):
    lab.turned = True
    lab.build("b1", ASK)
    fix = {"id": "C3", "op": "fix_split", "how": "script", "code": NUDGE, "base": "b1", "note": "x"}
    assert not lab.build("b2", [*ASK, fix]).ok and lab.stop("b2")["kind"] == "split"
    lab.turned = False
    r = lab.build("b3", [*ASK, fix, {"id": "C4", "op": "fix_spot", "how": "fill_with", "volume_mesher": "delaunay", "base": "b2",
                                 "note": "x"}])
    assert r.ok and lab.made == {"surface": 0, "fill": 1}, (r.error, lab.made)
    row = next(a for a in r.applied if a["id"] == "C3")
    assert not row["done"] and "filled again since" in row["note"], row


def test_a_mesher_that_dies_in_the_split_keeps_the_fill(lab, monkeypatch):
    def dies(*_a):
        lab.dies = True
        raise KeyboardInterrupt
    monkeypatch.setattr(split_hex, "_split", dies)
    monkeypatch.setattr(GF, "_build", _swallow(GF._build))
    r = lab.build("b1", ASK)
    at = lab.stop("b1")
    assert not r.ok and at["kind"] == "crash" and at["stage"] == split_spot.STAGE and at["filled_kept"], (r.error, at)
    assert FILLED.kept(lab.run / "builds" / "b1") and lab.made == {"surface": 1, "fill": 1}


def _swallow(build):
    def run(job):
        try:
            build(job)
        except KeyboardInterrupt:
            pass
    return run


def test_new_nodes_with_no_nearest_point_on_the_cad_are_all_told(tmp_path, monkeypatch):
    import gmsh
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.test_engineer_split_hex import _tets
    _tets(gmsh, SP.bracket_with_holes(tmp_path), 4.0)
    try:
        monkeypatch.setattr(gmsh.model, "getClosestPoint", lambda *a: (_ for _ in ()).throw(RuntimeError("curve is null in projection")))
        with pytest.raises(SPOT.Stopped) as got:
            split_hex.split(gmsh, 0.1)
    finally:
        gmsh.finalize()
    stop = got.value
    assert stop.count == len(stop.at) >= 1 and stop.faces and stop.parts == [1] and "curve is null" in str(stop)


def test_the_split_says_where_its_worst_shape_is_when_it_is_under_the_limit():
    rec = {"moved": 0, "under_floor": 2, "of": 40, "floor": 0.1, "worst": 0.05,
           "worst_at": {"at_mm": [1.0, 2.5, 3.0], "part": "P1", "faces": ["F4"]}}
    assert split_hex.words(rec) == ("2 of the 40 hexahedra of the split are under the shape limit 0.1 (scaled Jacobian), the worst 0.05 "
                                    "at (1, 2.5, 3) mm in P1 on F4")
