"""Step 9 on a thin sheet, through the route Opus uses: a finished sheet changed at its places by the tools or Opus's own script."""
import json

import numpy as np
import pytest
from tests.unit.engineer.recorded import SAID
from tests.unit.engineer.test_mesh_as import _bracket, _c

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import finished_spot as FIN
from meshpipeline.engineer.routes import sheet_fea as SF
from meshpipeline.engineer.routes.gmsh_fea import GmshFea
from meshpipeline.engines import cell_ways as CW
from meshpipeline.engines import shell_mark as SM

#: the example the script's text gives, word for word
EXAMPLE = FIN.SCRIPTS["sheet"].split("Example: ", 1)[1]
WHOLE = [_c(["all"], "thin_sheet"), {"id": "C2", "op": "size", "where": ["all"], "size_mm": 5.0}]


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    d = tmp_path_factory.mktemp("sheet")
    route, run = GmshFea(str(_bracket(d)), 1.0), d / "run"
    route.scene(run)
    got = route.build(run, "b1", WHOLE)
    assert got.ok, got.to_dict()
    return route, run, got


def _fix(base, name, **c):
    route, run, _b = base
    got = route.build(run, name, [*WHOLE, {"id": "C3", "op": "rework", "base": "b1", **c}])
    return got, next(a for a in got.applied if a["id"] == "C3")


def _mesh(base, name):
    X, quads, _q, trias, _t = SF.read_msh(base[1] / "builds" / name / SF.WORK / "shell.msh")
    return X, quads, trias


def _middles(base, name):
    X, quads, trias = _mesh(base, name)
    return {tuple(p) for e in (quads, trias) if len(e) for p in np.round(X[e].mean(axis=1), 6)}


def test_the_finished_sheet_names_every_way_and_the_script(base):
    code, raw = FIN.stop(base[0], base[1], "b1")
    ways = code.ways(raw)
    assert set(ways) == {"size", "improve", "script"} and not any(w.cannot for w in ways.values())
    assert "ELEMENTS" in ways["script"].says


def test_the_example_script_fills_two_places_and_changes_nothing_else(base):
    # (two places wide enough for quads to be filled in well: at 6 and 8 mm this very script's quads were refused, 2 and 3 more of
    # them past the solvers' limits, with the numbers told; triangles were taken at every width)
    at = [{"point": [18.0, 8.0, 2.0], "radius_mm": 10.0}, {"point": [18.0, 32.0, 2.0], "radius_mm": 10.0}]
    got, row = _fix(base, "s1", tool="script", where={"places": at}, args={"code": EXAMPLE})
    assert got.ok and row["done"], got.to_dict()
    assert "your script took" in row["note"] and "b1's, untouched" in row["note"], row
    was, now = _middles(base, "b1"), _middles(base, "s1")
    gone = np.array(sorted(was - now))
    assert len(gone) and all(min(np.linalg.norm(p[:2] - np.array(w["point"][:2])) for w in at) < 14.0 for p in gone)


def test_a_script_over_the_hole_keeps_its_rim_on_the_cad(base):
    code = ("from math import *\n"
            "rows = around(SPOT['elements'])\nmore, new = fill(rows, 2.5, quads=False)\n"
            "NODES, GONE, NEW = np.vstack([NODES, more]), SPOT['elements'], new\nprint(len(rows), 'rows')")
    got, row = _fix(base, "s2", tool="script", where={"point": [40.0, 20.0, 2.0], "radius_mm": 9.0}, args={"code": code})
    assert got.ok and row["done"] and "it printed: 2 rows" in row["note"], got.to_dict()
    X, quads, trias = _mesh(base, "s2")
    P = X[np.unique(np.r_[quads.ravel(), trias.ravel()])]
    r = np.linalg.norm(P[P[:, 2] < 1.5][:, :2] - [40.0, 20.0], axis=1)
    assert len(trias) and np.allclose(r[r < 5.5], 5.0, atol=1e-3) and (r < 5.5).sum() >= 4


@pytest.mark.parametrize("code,why", [
    ("GONE = SPOT['elements'][:1]", "no new element meets the kept one"),
    ("GONE = SPOT['elements'][:1]; NEW = [ELEMENTS[GONE[0]][:3]]", "no new element meets the kept one"),
    ("NEW = [[*fill(around(SPOT['elements']))[1][0]]]", "more elements meet than met there before"),
    ("pass", "counts as a look, not as a fix\nit printed nothing"),
    ("print('row 0')\nprint('row 1')", "it counts as a look, not as a fix\nit printed:\nrow 0\nrow 1"),
    ("raise ValueError('no way')", "ValueError: no way"),
    ("NEW = [[0, 1, 10**9]]", "3 or 4 different rows"),
])
def test_what_does_not_fit_is_said_and_nothing_is_built(base, code, why):
    got, row = _fix(base, "bad", tool="script", where={"point": [55.0, 20.0, 2.0], "radius_mm": 4.0}, args={"code": code})
    assert not got.ok and row["done"] is False and why in got.error + row["note"], got.to_dict()


def test_several_places_and_the_bad_elements_are_each_a_place(tmp_path):
    two = {"id": "C3", "tool": "remesh_size", "args": {"size_mm": 2.0},
           "where": {"places": [{"point": [1, 2, 3], "radius_mm": 4}, {"box": [0, 0, 0, 2, 2, 2]}]}}
    got = SF.marks_at(3, two, "a thin sheet", None, {}, tmp_path)
    assert [m["ordinal"] for m in got] == [3, 4] and got[0]["center_m"] == [0.001, 0.002, 0.003]
    bad = {**two, "where": {"bad": True}}
    assert "no element" in SF.marks_at(1, bad, "a thin sheet", None, {}, tmp_path)
    np.savez(tmp_path / "mesh_facts.npz", BC=np.array([[0.0, 0, 0], [0.5, 0, 0], [50.0, 0, 0]]), BH=np.ones(3))
    got = SF.marks_at(1, bad, "a thin sheet", None, {}, tmp_path)
    assert len(got) == 2 and {round(m["center_m"][0] * 1e3, 3) for m in got} == {0.25, 50.0}
    one = SF.marks_at(1, {**bad, "tool": "script", "args": {"code": "x"}}, "a thin sheet", None, {}, tmp_path, 6)
    assert len(one) == 1 and len(one[0]["places"]) == 2 and one[0]["cores"] == 6


def test_the_bad_elements_of_a_sheet_are_kept_for_its_places(base):
    with np.load(base[1] / "builds" / "b1" / "mesh_facts.npz") as z:
        n = json.loads((base[1] / "builds" / "b1" / "mesh_facts.json").read_text())["bad_elements"]["under_floor"]
        assert len(z["BC"]) == len(z["BH"]) == len(z["BQ_shape"]) == n


def test_a_box_changes_what_stands_in_it_and_never_a_hole_beside_it(base):
    """22 Dec: 1.5 mm asked in a box over the bend laid a hole's ring 20 mm away anew, changed nothing in the box and read "done"."""
    lo, hi = np.array([50.0, 1.0, 0.0]), np.array([64.0, 39.0, 3.0])
    got, row = _fix(base, "box", tool="remesh_size", where={"box": [*lo, *hi]}, args={"size_mm": 2.5})
    # (made, or told as not made: which of the two ways fits hangs on the processor)
    assert got.ok and (row["done"] or row["changed"] and row["note"].startswith("not as asked: ")), got.to_dict()
    was, now = _middles(base, "b1"), _middles(base, "box")
    held = {p for p in was if ((np.array(p) >= lo) & (np.array(p) <= hi)).all()}
    assert held and not held & now                                                     # (every element in the box is another one)
    X, quads, trias = _mesh(base, "b1")
    at = {tuple(p): set(e) for e in [*map(list, quads), *map(list, trias)] for p in [np.round(X[e].mean(axis=0), 6)]}
    beside, near = (was - now) - held, set(held)
    for _row in range(2):                                                              # (and past it only the two rows that join a cut in three)
        corners = set().union(*(at[p] for p in near))
        near |= {p for p in beside if at[p] & corners}
    assert beside <= near, beside - near
    X, quads, _t = _mesh(base, "box")
    rim = X[np.unique(quads)]
    rim = rim[np.abs(np.linalg.norm(rim[:, :2] - [40.0, 20.0], axis=1) - 5.0) < 1e-3]
    X0, quads0, _t = _mesh(base, "b1")
    rim0 = X0[np.unique(quads0)]
    assert len(rim) == (np.abs(np.linalg.norm(rim0[:, :2] - [40.0, 20.0], axis=1) - 5.0) < 1e-3).sum()
    middles = X[quads].mean(axis=1)
    there = quads[((middles >= lo) & (middles <= hi)).all(axis=1)]
    two = CW.of(X, there)
    mine = [*CW.numbers(two).values()] if two else [np.linalg.norm(X[there] - X[np.roll(there, 1, axis=1)], axis=2).mean()]
    told = [float(w.split()[0]) for w in row["note"].split(" -> ")[1].split(" there")[0].split("; ")[0].split(", ")]
    assert told == pytest.approx(mine, rel=0.01), row                                  # (told of what stands in the box, and of nothing else)
    assert row["done"] is all(SM.SIZE_BAND[0] * 2.5 <= v <= SM.SIZE_BAND[1] * 2.5 for v in mine), row


def test_a_box_round_one_whole_hole_is_about_that_hole(base):
    got, row = _fix(base, "boxhole", tool="remesh_size", where={"box": [30.0, 10.0, 0.0, 50.0, 30.0, 3.0]}, args={"size_mm": 1.5})
    X, quads, _t = _mesh(base, "boxhole")
    r = np.linalg.norm(X[np.unique(quads)][:, :2] - [40.0, 20.0], axis=1)
    assert got.ok and row["done"] and 18 <= (np.abs(r - 5.0) < 1e-3).sum() <= 24, row


def test_a_place_off_the_sheet_is_said(base):
    got, row = _fix(base, "off", tool="script", where={"point": [500.0, 0.0, 0.0], "radius_mm": 2.0}, args={"code": EXAMPLE})
    assert not got.ok and "no element of the sheet lies at that place" in row["note"], row


def test_a_script_can_also_make_the_whole_sheet_again_and_then_takes_no_place():
    raw = {"stage": FIN.STAGE, "kind": "finished", "count": 0, "in_place": {"kind": "sheet"}}
    way, a = FIN.ways(raw)["script"], {"how": "script", "code": "x = 1", "why": "four patches"}
    assert "more.whole" in way.says and "needs" in FX.wrong(a, FIN.ways(raw))
    assert not FX.wrong({**a, "more": {"whole": True}}, FIN.ways(raw))
    assert FIN.own({**a, "more": {"whole": True}}, raw) == {"op": "script", "code": "x = 1", "for": "thin sheet", "whole": True}
    with pytest.raises(ValueError, match="no place"):
        FIN.own({**a, "more": {"whole": True}, "at_mm": [[1.0, 2.0, 3.0]], "reach_mm": 2.0}, raw)
    # a mix that kept nothing to open at one place: the whole is still open to a script, and a place is not
    shut = {**raw, "in_place": {"kind": "sheet", "cannot": {"all": "this mix kept nothing to change one place of"}}}
    assert not FX.wrong({**a, "more": {"whole": True}}, FIN.ways(shut)) and FIN.ways(shut)["size"].cannot
    assert "whole" in FX.wrong({**a, "at_mm": [[1.0, 2.0, 3.0]]}, FIN.ways(shut))


def test_a_mesh_made_by_a_script_takes_a_second_script_with_another_size(tmp_path):
    """22 Dec: the first script's elements came out at 21 mm for 3, Opus wrote it again at once, and was refused
    five times with "no build has stopped or left a mesh yet", the mesh lying right there."""
    from tests.unit.engines.test_shell_spot import _plate

    from meshpipeline.engineer import controls as CTL
    from meshpipeline.engineer.session import EngineerSession
    from meshpipeline.sandbox import picture_jail
    if not picture_jail.available()[0]:
        pytest.skip("this machine locks no script down")

    def sheet(size):
        return ("gmsh.model.occ.addRectangle(0, 0, 1, 100, 60)\ngmsh.model.occ.synchronize()\n"
                f"gmsh.option.setNumber('Mesh.MeshSizeMax', {size})\ngmsh.option.setNumber('Mesh.MeshSizeMin', {size})\n"
                "gmsh.option.setNumber('Mesh.Algorithm', 8)\ngmsh.option.setNumber('Mesh.RecombineAll', 1)\ngmsh.model.mesh.generate(2)\n")
    route, run = GmshFea(str(_plate(tmp_path)), 1.0), tmp_path / "run"
    route.scene(run)
    first = [*WHOLE, {"id": "C3", "op": "script", "code": sheet(20), "for": "thin sheet", "note": "its own sheet"}]
    r = route.build(run, "b1", first)
    assert r.ok, r.error
    s = EngineerSession(run, purpose="fea", routes={"gmsh": route}, engineer=None, checker=None)
    s.s.update(engine="gmsh", controls=[dict(c) for c in first], next_build=2, next_control=9)
    s.s["builds"] = {"b1": {**r.to_dict(), "engine": "gmsh", "controls": [dict(c) for c in first]}}
    s.t = {"warnings": [], "best": "b1", "builds": ["b1"], "lines": []}
    again = {"how": "script", "code": sheet(5), "why": "the elements came out far too large"}
    assert "whole" in s._t_fix_spot(dict(again), None)["refused"]           # (with no place it says what is missing)
    got = s._t_fix_spot({**SAID, **again, "more": {"whole": True}}, None)
    assert got.get("set") and got["next"] == "build", got
    assert [c["code"] for c in s.s["controls"] if c["op"] == "script"] == [sheet(5)]
    n = route.build(run, "b2", CTL.in_force(s.s["controls"]))
    assert n.ok, n.error
    assert n.elements > 8 * r.elements
    X, quads, _q, trias, _t = SF.read_msh(run / "builds" / "b2" / SF.WORK / "shell.msh")
    scale = 100.0 / np.ptp(X[:, 0])
    edge = np.concatenate([np.linalg.norm(X[e] - X[np.roll(e, -1, axis=1)], axis=2).ravel() for e in (quads, trias) if len(e)])
    assert np.median(edge) * scale == pytest.approx(5.0, rel=0.15)


@pytest.mark.parametrize("changed", [True, False])
def test_a_fix_that_changed_the_mesh_and_missed_its_size_stays_among_the_commands(changed):
    from types import SimpleNamespace

    from meshpipeline.engineer.session import EngineerSession
    fix = {"id": "C3", "op": "rework", "base": "b1", "tool": "remesh_size"}
    run = object.__new__(EngineerSession)
    run.s = {"controls": [*WHOLE, fix]}
    row = {"id": "C3", "op": "rework", "done": False, "note": "not as asked: ...", **({SF.CHANGED: True} if changed else {})}
    run._write_stop(None, "b2", SimpleNamespace(ok=True, applied=[row]), run.s["controls"])
    assert (fix in run.s["controls"]) is changed
