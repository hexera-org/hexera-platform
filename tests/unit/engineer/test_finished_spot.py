# Responsibility: Verify a bad spot on a FINISHED solid mesh is fixed as one where a build stopped is (the pipeline's step 9):
#   fix_spot goes on from the mesh that stands, with the tools and Opus's own script, only that spot changes, what does not
#   fit comes back with the reason, and a fix that broke is a stop with its place, its ways and the script again.
# Boundaries: a long bar with a block bonded on it, through the real session and route; a flow mesh's cells are
#   test_spot_script and test_engineer_hexcore_rework, the region tools test_fast_rework.
from __future__ import annotations

import json
import re

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from tests.unit.engineer.recorded import SAID  # noqa: E402

from meshpipeline.contracts import fix_spot as FX  # noqa: E402
from meshpipeline.engineer import controls as CTL  # noqa: E402
from meshpipeline.engineer import finished_spot as FIN  # noqa: E402
from meshpipeline.engineer.routes.base import BuildResult  # noqa: E402
from meshpipeline.engineer.routes.gmsh_fea import GmshFea  # noqa: E402
from meshpipeline.engineer.session import EngineerSession  # noqa: E402
from meshpipeline.engines.gmsh.msh_file import MshFile  # noqa: E402
from meshpipeline.sandbox import picture_jail  # noqa: E402

PLAIN = [{"id": "C1", "op": "elements", "kind": "tetrahedra", "order": 2},
         {"id": "C2", "op": "size", "where": ["all"], "size_mm": 2.5},
         {"id": "C3", "op": "joints", "how": "bonded", "gap_mm": 0.1}]
#: the elements there each cut into four round their own middle: every face stays, so it always fits
STAR = """
print(len(SPOT["cells"]), "elements at", sorted({name for name, c, f in WALL if c in set(SPOT["cells"])}))
for c in SPOT["cells"]:
    top = len(NODES)
    NODES = np.vstack([NODES, NODES[np.unique(np.concatenate(CELLS[c]))].mean(axis=0)])
    NEW += [[*f, top] for f in CELLS[c]]
GONE = SPOT["cells"]
"""
AGAIN = """
more, tets = fill(around(SPOT["cells"]))
NODES, GONE, NEW = np.vstack([NODES, more]), SPOT["cells"], tets
"""


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    run = tmp_path_factory.mktemp("run")
    step = run / "bar.step"
    gmsh.initialize(["-noenv"], readConfigFiles=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.add("drawn")
    bar = gmsh.model.occ.addBox(0, 0, 0, 160, 12, 8)
    gmsh.model.occ.cut([(3, bar)], [(3, gmsh.model.occ.addCylinder(20, 6, -1, 0, 0, 10, 2.5))])
    gmsh.model.occ.addBox(100, 2, 8, 10, 8, 6)
    gmsh.model.occ.synchronize()
    gmsh.write(str(step))
    gmsh.model.remove()
    route = GmshFea(step, threads=1)
    route.scene(run)
    r = route.build(run, "b1", PLAIN)
    assert r.ok, r.error
    yield route, run, r
    gmsh.finalize()


def session(built):
    route, run, r = built
    s = EngineerSession(run, purpose="fea", routes={"gmsh": route}, engineer=None, checker=None)
    s.s.update(engine="gmsh", controls=[dict(c) for c in PLAIN], next_build=2)
    s.s["builds"] = {"b1": {**r.to_dict(), "engine": "gmsh", "controls": [dict(c) for c in PLAIN]}}
    s.t = {"warnings": [], "best": "b1", "builds": ["b1"], "lines": []}
    s.s["next_control"] = 9
    return s


def elements(path):
    m = MshFile.read(path)
    ids, xyz, _ = m.getNodes()
    at = np.full(int(ids.max()) + 1, -1)
    at[ids] = np.arange(len(ids))
    _k, (tags,), (conn,) = m.getElements(3)
    return tags, xyz.reshape(-1, 3)[at[conn.reshape(len(tags), -1)]]


def locked():
    if not picture_jail.available()[0]:
        pytest.skip("this machine locks no script down")


def test_every_way_of_the_route_and_the_script_is_open_on_a_finished_mesh(built):
    s = session(built)
    bid, raw, code = s._finished_at()
    ways = code.ways(raw)
    assert bid == "b1" and code is FIN and set(ways) == {"size", "improve", "move", "even", "through", "band", "script"}
    assert not any(w.cannot for w in ways.values())
    got = FIN.told(code, raw)
    assert set(got["ways"]) == set(ways) and "GONE" in got["ways"]["script"] and "in_place" not in str(FX.told(raw, FIN.STAGE, ways))


def test_its_own_script_changes_the_spot_of_a_finished_mesh_and_nothing_else(built):
    locked()
    route, run, _r = built
    s = session(built)
    got = s._t_fix_spot({**SAID, "how": "script", "code": AGAIN, "why": "the elements there are thin", "at_mm": [[60, 6, 4], [140, 6, 4]], "reach_mm": 4}, None)
    assert got.get("set") and got["next"] == "build", got
    fix = s.s["controls"][-1]
    assert fix["op"] == "rework" and fix["tool"] == "script" and fix["base"] == "b1" and len(fix["where"]["places"]) == 2
    r = route.build(run, "s1", CTL.in_force(s.s["controls"]))
    assert r.ok, r.error
    row = next(x for x in r.applied if x.get("id") == fix["id"])
    if not row["done"]:                        # (gmsh's own refill may be worse there: then it is said, with the numbers)
        assert "past a limit where there were" in row["note"], row
        return
    (t0, X0), (t1, X1) = elements(run / "builds" / "b1" / "mesh.msh"), elements(run / "builds" / "s1" / "mesh.msh")
    _s, i, j = np.intersect1d(t1, t0, return_indices=True)
    assert np.array_equal(X1[i], X0[j]) and 0 < len(t0) - len(j) < 0.4 * len(t0)


@pytest.mark.parametrize("where", [
    {"point": [20, 9, 4], "radius_mm": None},                               # the hole's round wall
    {"box": [98, 1, 5, 112, 11, 11]},                                       # both sides of the bonded face
])
def test_the_new_elements_are_joined_in_on_the_cad_and_in_their_own_body(built, where, monkeypatch):
    """The join itself: the limits, which hold such thin elements back, are left out here."""
    locked()
    from meshpipeline.engineer import gmsh_facts as GF
    from meshpipeline.engines import fea_quality as FQ
    from meshpipeline.engines.gmsh import fea_region_tools as RT
    from meshpipeline.engines.gmsh import local_window as LW
    route, run, _r = built
    msh = MshFile.read(run / "builds" / "b1" / "mesh.msh")
    whole = LW.Whole.of(msh, GF.each_of(run / "builds" / "b1", msh))
    cad = RT.Cad(route.cad, load=lambda: GF.load(gmsh, route.cad, 1.0, None))
    held = FQ.limits_for
    monkeypatch.setattr(FQ, "limits_for", lambda order: [(k, lab, op, -1e9 if op == ">=" else 1e9, s) for k, lab, op, _v, s in held(order)])
    try:
        # (a curved element cut into four can turn one over: refused, rightly. gmsh's mesh is another each time, so the place shrinks)
        for r in (3.0, 2.0, 1.4, 1.0):
            rows, _said = whole.area({**where, **({"radius_mm": r} if "radius_mm" in where else {})})
            made, got = LW.rework(whole, cad, "script", rows, {"code": STAR, "with": {"cad": str(route.cad)}}, GF.tet_measures)
            if got.ok or "inside out" not in got.note or "radius_mm" not in where:
                break
    finally:
        cad.close()
    assert got.ok, got.note
    assert "it printed:" in got.note and len(made.tags) == len(whole.tags) + 3 * len(rows)
    assert LW.closed(made) == "" and LW.unnamed(made) == ""

    def room(w):
        X = w.xyz[w.row[w.conn[:, :4]]]
        v = np.abs(np.einsum("ij,ij->i", np.cross(X[:, 1] - X[:, 0], X[:, 2] - X[:, 0]), X[:, 3] - X[:, 0])) / 6
        return {int(b): v[w.vol == b].sum() for b in np.unique(w.vol)}
    a, b = room(whole), room(made)
    assert set(a) == set(b) and all(b[k] == pytest.approx(a[k], rel=1e-9) for k in a)


@pytest.mark.parametrize(("code", "why"), [
    ("GONE = SPOT['cells']", "have no new cell on them"),
    ("raise ValueError('nothing here to mend')", "nothing here to mend"),
    ("print('row 0')\nprint('row 1')", "it counts as a look, not as a fix\nit printed:\nrow 0\nrow 1"),
    ("c = CELLS[SPOT['cells'][0]][0][0]\nNODES[c] += 50", "FIXED moved|inside out|no volume|filled twice|stand off the part"),
])
def test_what_does_not_fit_comes_back_with_the_reason_and_the_ways_again(built, code, why):
    locked()
    route, run, _r = built
    s = session(built)
    got = s._t_fix_spot({**SAID, "how": "script", "code": code, "why": "x", "at_mm": [[60, 6, 4]], "reach_mm": 4}, None)
    assert got.get("set"), got
    r = route.build(run, f"w{len(code)}", CTL.in_force(s.s["controls"]))
    row = next(x for x in r.applied if x["op"] == "rework" and x.get("id"))
    assert not row["done"] and re.search(why, row["note"]), row
    s._reaches_opus(route, "b2", r, s.s["controls"])
    assert not any(c["op"] == "rework" for c in s.s["controls"])            # (what did not run is taken off)


def test_a_fix_that_broke_or_hung_on_a_finished_mesh_is_a_stop_with_its_place_and_every_way(built):
    route, _run, _r = built
    s = session(built)
    s._t_fix_spot({**SAID, "how": "size", "size_mm": 1.0, "why": "x", "at_mm": [[60, 6, 4]], "reach_mm": 4}, None)
    r = BuildResult(build_id="b2", ok=False, seconds=1.0, engine="gmsh", applied=[], notes=[], error="it said nothing for 600 s and was ended")
    s._reaches_opus(route, "b2", r, list(s.s["controls"]))
    s.s["builds"]["b2"] = {**r.to_dict(), "engine": "gmsh", "controls": []}
    stop = s._stop_told("b2")
    assert stop["step"] == FIN.STAGE and "said nothing for 600 s" in stop["reason"]
    assert stop["places"] == [{"point": [60, 6, 4], "radius_mm": 4.0}]
    assert {"script", "size", "improve"} <= set(stop["ways"])
    assert not any(c["op"] == "rework" for c in s.s["controls"])
    # and the next fix goes on from the mesh that stands
    again = s._t_fix_spot({**SAID, "how": "improve", "why": "x", "at_mm": [[60, 6, 4]], "reach_mm": 4}, None)
    assert again.get("set"), again
    assert s.s["controls"][-1]["base"] == "b1" and s.s["controls"][-1]["tool"] == "improve_quality"


def test_a_finished_mesh_of_hexahedra_is_changed_from_the_step_before_it_and_says_why(built, monkeypatch):
    import meshpipeline.engineer.routes.gmsh_fea as G
    route, run, _r = built
    facts = {**json.loads((run / "builds" / "b1" / "mesh_facts.json").read_text()), "kinds": {"tetrahedra": 10, "hexahedra": 1200}}
    was = G._read_json
    monkeypatch.setattr(G, "_read_json", lambda p: facts if str(p).endswith("mesh_facts.json") else was(p))
    _bid, raw, code = session(built)._finished_at()
    assert code is route.fixer and "1,200 hexahedra" in raw["why"] and "script" in code.ways(raw)


def test_only_commands_that_shape_the_mesh_hold_a_fix_in_place_back(built):
    ask = {**SAID, "how": "improve", "why": "x", "at_mm": [[60, 6, 4]], "reach_mm": 4}
    s = session(built)
    s.s["controls"].append({"id": "C9", "op": "exports", "formats": ["bdf"]})
    assert s._t_fix_spot(ask, None).get("set")
    s = session(built)
    s.s["controls"].append({"id": "C9", "op": "size", "where": ["F1"], "size_mm": 1.0})
    assert "size C9 set since" in s._t_fix_spot(ask, None)["refused"]


def test_places_are_carried_whole_and_an_answer_loses_nothing():
    a = {"how": "script", "why": "x", "code": "pass", "at_mm": [[1, 2, 3], [4, 5, 6]], "reach_mm": 2, "where": [{"box": [0, 0, 0, 1, 1, 1]}]}
    fix = FIN.own(a, {})
    assert len(fix["where"]["places"]) == 3 and FX.lost(a, fix) == ""
    assert FIN.own({"how": "script", "why": "x", "code": "pass"}, {})["where"] == {"bad": True}
    with pytest.raises(ValueError, match="reach_mm"):
        FIN.own({"how": "improve", "why": "x", "at_mm": [[1, 2, 3]]}, {})


def test_the_bad_cells_are_told_as_the_places_they_make_not_one_by_one():
    along = np.linspace(0, 40, 400)
    strips = np.concatenate([np.column_stack([along, np.full(400, y), np.zeros(400)]) for y in (0.0, 10.0, 25.0)])
    C = np.concatenate([strips, [[100.0, 0, 0]]])
    got = FIN.groups({"BC": C, "BH": np.full(len(C), 0.5), "BQ_shape": np.linspace(0.01, 0.09, len(C))},
                     [{"at_mm": [20, 10, 0], "touches": ["F3", "F9"]}])
    assert [g["cells"] for g in got] == [400, 400, 400, 1]
    first = next(g for g in got if g["at_mm"][1] == 10.0)
    assert first["touches"] == ["F3", "F9"] and first["box_mm"][0] == -0.25 and first["box_mm"][3] == 40.25
    assert min(np.linalg.norm(C - first["at_mm"], axis=1)) < 0.01 and got[-1]["at_mm"][0] == 100.0


@pytest.mark.parametrize(("left", "why"), [(b"", "is empty"), (b"$MeshFormat\n4.1 1 8\n" + b"x" * 9000, "stops before its end"), (None, "is not there")])
def test_a_build_whose_mesh_file_is_not_whole_is_a_stop(tmp_path, left, why):
    f = tmp_path / "mesh.msh"
    if left is not None:
        f.write_bytes(left)
    assert why in FIN.not_whole(str(f))
    f.write_bytes(b"$MeshFormat\n4.1 1 8\n" + b"x" * 9000 + b"\n$EndElements\n")
    assert FIN.not_whole(str(f)) == ""


def test_a_flow_mesh_is_read_back_file_by_file(tmp_path):
    p = tmp_path / "polyMesh"
    p.mkdir()
    for name in ("points", "faces", "owner", "neighbour", "boundary"):
        (p / name).write_text("FoamFile {}\n1\n(\n0\n)\n// ***** //\n")
    assert FIN.not_whole(str(p)) == ""
    (p / "owner").write_text("FoamFile {}\n9\n(\n0\n")
    assert "owner stops before its end" in FIN.not_whole(str(p))


def test_every_bad_cell_is_told_with_its_part_not_only_the_listed_worst(tmp_path):
    # (a real hinge, 22 Dec: 30 listed rows in one small body beside "321 under the floor" became "all in the two tiny pieces")
    here = tmp_path / "builds" / "b1"
    here.mkdir(parents=True)
    at = np.array([[0, 0, 0]] * 5 + [[50, 0, 0]] * 2 + [[90, 0, 0]], float)
    np.savez(here / "mesh_facts.npz", BC=at, BH=np.ones(8), BQ_shape=np.linspace(0.01, 0.08, 8), BP=np.array([3] * 5 + [1, 2, 2]))
    got = FIN.lie_in(FIN.counted(tmp_path, "b1", []))
    assert got["by_part"] == {"P3": 5, "P2": 2, "P1": 1}
    assert [(g["cells"], g["in"]) for g in got["they_lie_in"]] == [(5, {"P3": 5}), (2, {"P1": 1, "P2": 1}), (1, {"P2": 1})]
    assert FIN.lie_in(FIN.counted(tmp_path, "b2", [])) == {}


def test_the_look_at_bad_elements_counts_every_one_by_its_part(built):
    route, run, r = built
    with np.load(run / "builds" / "b1" / "mesh_facts.npz") as z:
        assert len(z["BP"]) == len(z["BC"])
    s = session(built)
    look, _pics, _end = s._t_look_bad_elements({"closeups": 0}, None)
    assert sum((look.get("by_part") or {}).values()) == look["under_floor"]


def test_a_boundary_off_the_cad_is_told_the_farthest_first():
    from types import SimpleNamespace
    gap = {"max_mm": 0.843, "max_at_mm": [1, 2, 3], "max_face": "F7", "bar": "0.25 of the element size there",
           "spots": [{"at_mm": [4, 5, 6], "gap_mm": 0.563, "bar_mm": 0.1, "face": "F2"}]}
    rows = EngineerSession._off_the_cad(SimpleNamespace(facts={"gap_to_cad": gap}))
    assert [(x["off_mm"], x["face"]) for x in rows] == [(0.843, "F7"), (0.563, "F2")]
    assert EngineerSession._off_the_cad(SimpleNamespace(facts={"gap_to_cad": {"max_mm": 0.01, "spots": []}})) == []
