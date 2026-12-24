"""EVERY ARGUMENT OF A FIX IS CARRIED OUT AS GIVEN OR REFUSED AT ONCE (a box and a radius were once dropped
without a word, and nearly all of the wall was lowered for "only at these spots"): each way of each mesher with every argument, each with
an odd value, looked for in the mesher's own input files and in the mesh; and what lies outside the area as it was."""
from __future__ import annotations

import contextlib
import json
import re
from types import SimpleNamespace

import numpy as np
import pytest
from tests.unit.engineer.recorded import SAID
from tests.unit.engineer.test_foam_spot import DICT, GOT, SIZE, _build, _run
from tests.unit.engineer.test_hexcore_spot import PLAN, _box, case  # noqa: F401 - the fixture

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.engineer import cfd_wall as CW
from meshpipeline.engineer import fix_args as FA
from meshpipeline.engineer import fix_measured as FM
from meshpipeline.engineer import foam_spot as FS
from meshpipeline.engineer import plane_spot as PS
from meshpipeline.engineer import sheet_spot as SS
from meshpipeline.engineer import spot as SPOT
from meshpipeline.engineer import surface_fix as TF
from meshpipeline.engineer.routes import hexcore_spot as SC
from meshpipeline.engines import shell_spot as SH
from meshpipeline.engines.bodyfit import bodyfit_mesh as BM
from meshpipeline.engines.bodyfit import grown_layers as GL
from meshpipeline.engines.bodyfit import hexcore as HX
from meshpipeline.engines.bodyfit import plan as P
from meshpipeline.engines.bodyfit import prism_layers as PL
from meshpipeline.engines.bodyfit import spot_fill as SF
from meshpipeline.engines.snappy import stages as ST

#: an odd value for each argument a fix can have: none of them is a default anywhere
ODD = {"parts": ["P7"], "faces": ["F2"], "where": [{"box": [1, 2, 3, 4, 5, 6.5]}, {"point": [7, 8, 9.5], "radius_mm": 0.31}],
       "at_mm": [[11.3, 7.9, 0.0]], "reach_mm": 3.17, "count": 0, "height": 0.37, "size_mm": 0.83, "code": "pass"}
#: every step of every mesher that can stop, with stops that between them open every way it has
STEPS = {"FEA": (SPOT, [{"kind": "crossing", "faces": ["F9"], "parts": ["P1", "P2"]}, {"kind": "surface", "faces": ["F9"]},
                        {"kind": "volume"}, {"kind": "no_solid"}]),
         "hex core": (SC, [{"kind": "fill", "layers": 5, "all_mm": [[1, 1, 1]]}, {"kind": "join", "layers": 5}, {"kind": "cells", "layers": 0},
                           {"kind": "cells", "layers": 5, "grown_by": "gmsh"}, {"kind": "cells", "layers": 5, "mesh_stands": True}]),
         "CFD wall": (CW, [{"stage": CW.STAGE, "kind": "faces", "surface_kept": True, "faces": ["F9"]},
                           {"stage": CW.STAGE, "kind": "died"}, {"stage": CW.STAGE, "kind": "no_fluid"}]),
         "Snappy": (FS, [{"kind": k, "at_mm": at} for k in ("castellated", "snapped", "layered") for at in ([[1, 1, 1]], [])]
                         + [{"kind": "layered", "at_mm": [[1, 1, 1]], "finished_mesh_kept": True, "mesh_is_valid_but_for_skewed_faces": True},
                            {"kind": "snapped", "crashed": True}]),
         **{name: (code, [{"at_mm": [[1, 1, 1]]}, {}, {"crashed": True}, {"finished_mesh_kept": True, "mesh_is_valid": True}])
            for name, code in (("cfMesh", TF.CFMESH), ("Netgen", TF.NETGEN), ("VMTK", TF.VMTK))},
         "shell": (SH, [{"stage": s, "faces": ["S1"], "at_mm": [[1, 1, 1]], "gaps": [{"wall": "w1", "near": [{"wall": "w2"}]}]}
                        for s in ("mid-surface", "gaps", "faces", "mesh")] + [{"stage": "faces", "only_face": True}]),
         "thin sheet": (SS, [{"stage": SS.STAGE}]), "2D section": (PS, [{"stage": PS.STAGE}, {"stage": PS.STAGE, "mesh_kept": True, "at_mm": [[1, 1, 1]], "reach_mm": 2.0}])}
MORE = {"plates": False, "slivers": False, "walls_out": [["F1", "F2"]], "walls": [["w1", "w2"]], "tolerance": 4.7, "iterations": 37,
        "feature_iterations": 23, "smoothing": 0, "distance_mm": 5.3, "fold_deg": 41.0, "first_mm": 0.043, "total_mm": 0.47,
        "growth": 1.31, "run_on": True, "degrees": 47.0, "width_mm": 0.29}


def _least(way):
    """The least a way can be asked with."""
    a: dict = {}
    for need in way.needs:
        k = need.split("|")[0]
        if k == "more":
            a["more"] = {way.more[0]: MORE[way.more[0]]}
        elif k in way.more:
            a.setdefault("more", {})[k] = MORE[k]
        else:
            a[k] = way.by[-1] if k == "by" else ODD[k]
    return a


@pytest.mark.parametrize("mesher", STEPS)
def test_every_argument_of_every_way_arrives_or_is_refused_by_name(mesher):
    step, stops = STEPS[mesher]
    # (its words to the user go beside the fix, never into its command: contracts/fix_words)
    assert {*ODD, "how", "step", "by", "more", *SAID} == set(FX.PROPERTIES), "a new argument needs its odd value here"
    seen, all_ = set(), set()
    for stop in stops:
        ways = step.ways(stop)
        for how, way in ways.items():
            all_.add(how)
            if way.cannot:
                assert way.cannot in FX.wrong({"how": how, "why": "x", **_least(way)}, ways)
                continue
            seen.add(how)
            least = {"how": how, "why": "x", **_least(way)}
            uses = way.uses()
            for k, v in {**ODD, "by": "nobody", "box": [1, 2, 3], "radius": 4, "radius_mm": 4, "mesher": "hxt"}.items():
                if k in uses:
                    continue
                said = FX.wrong({**least, k: v}, ways)
                assert k in said and str(v)[:12] in said and "nothing was set" in said, (how, k, said)
                assert all(u in said for u in uses if u != "more"), said
            assert "more." in FX.wrong({**least, "more": {**least.get("more", {}), "colour": 3}}, ways)
            if how in ("repair", "give_up"):        # (carried out by the session itself: nothing is meshed)
                continue
            assert FX.wrong(least, ways) == "", (how, FX.wrong(least, ways))
            for k in uses:
                if k in ("by", "more"):
                    continue
                # what is taken is in the step's own command whole, or refused beside what cannot go with it
                a = {**{x: y for x, y in least.items() if not (k == "height" and x == "count" or k == "count" and x == "height")}, k: ODD[k]}
                if mesher == "FEA" and how in ("size", "again") and k in ("faces", "size_mm"):       # (a size is a face's)
                    a |= {"faces": ODD["faces"], "size_mm": ODD["size_mm"]}
                    a["by"] = "meshadapt" if how == "again" else None
                if mesher in ("FEA", "2D section") and k in ("at_mm", "reach_mm"):                  # (a place is both)
                    a |= {x: ODD[x] for x in ("at_mm", "reach_mm", "size_mm") if x in uses}
                got = step.own(dict(a), dict(stop))
                assert FX.lost(a, got) == "" and ODD[k] in list(got.values()), (how, k, got)
            for k in way.more:
                a = {**least, "more": {k: MORE[k]}}
                got = step.own(dict(a), dict(stop))
                assert MORE[k] in list(got.values()) and got[k] == MORE[k] and FX.lost(a, got) == ""
    # (VMTK and a flat section have no size in one place; what waits at a sheet's own stop runs at the stops inside its build, tested as those)
    waits = {"VMTK": {"size"}, "2D section": {"size"}, "thin sheet": {h for s in ("gaps", "faces") for h, w in SH.ways({"stage": s}).items() if not w.cannot}}
    assert "script" in seen and all_ - seen <= waits.get(mesher, set()), "a way no stop here can run is not tested"


def test_two_arguments_that_cannot_go_together_are_said_not_dropped():
    stop = STEPS["CFD wall"][1][0]
    a = {"how": "script", "why": "x", "code": "pass", "faces": ["F2"], "at_mm": ODD["at_mm"]}
    assert FX.wrong(a, CW.ways(stop)) == "" and "at_mm" in FX.lost(a, CW.own(dict(a), stop))
    a = {"how": "again", "why": "x", "by": "frontal", "size_mm": 0.83}
    stop = STEPS["FEA"][1][2]
    assert FX.wrong(a, SPOT.ways(stop)) == ""
    with pytest.raises(ValueError, match="size_mm: a filler has no size"):
        SPOT.own(dict(a), stop)
    # nothing given says nothing, and a nought is given
    ways = SPOT.ways(stop)
    assert not FX.wrong({"how": "again", "why": "x", "by": "frontal", "faces": [], "code": "", "more": {}, "reach_mm": None}, ways)
    assert "count" in FX.wrong({"how": "again", "why": "x", "by": "frontal", "count": 0}, ways)


@pytest.mark.parametrize("where, fine", [([{"box": [1, 2, 3, 4, 5, 6]}], True), ([{"point": [1, 2, 3], "radius_mm": 2}], True), ([], True),
                                         ([{"point": [1, 2, 3]}], False), ([{"box": [1, 2, 3]}], False), ([{"box": [1, 2, 3, 4, 5, 6], "size": 2}], False),
                                         ([{"sphere": [1, 2, 3, 4]}], False), ({"box": [1, 2, 3, 4, 5, 6]}, False), (["F1"], False)])
def test_a_place_is_a_box_or_a_point_with_its_radius(where, fine):
    said = FX.wrong({"how": "layers", "why": "x", "count": 0, "where": where}, SC.ways(STEPS["hex core"][1][0]))
    assert (said == "") == fine and (fine or "where" in said)


def test_an_area_is_read_whole_or_refused():
    a = FA.area({"at_mm": [[1, 2, 3], [4, 5, 6]], "reach_mm": 2.5, "faces": ["F3"],
                 "where": [{"box": [4, 5, 6, 1, 2, 3]}, {"point": [7, 8, 9], "radius_mm": 0.5}, "F4"]})
    assert a.balls == [[1, 2, 3, 2.5], [4, 5, 6, 2.5], [7, 8, 9, 0.5]] and a.boxes == [[1, 2, 3, 4, 5, 6]] and a.faces == ["F4", "F3"]
    assert FA.area({"at_mm": [[1, 2, 3]]}).at == [[1, 2, 3]] and FA.area({"radius_mm": 2}).radius == 2
    assert FA.area({"where": [{"point": [1, 2, 3]}], "radius_mm": 2}).balls == [[1, 2, 3, 2]]
    for bad, word in (({"reach_mm": 1, "radius_mm": 2}, "same thing"), ({"at_mm": [[1, 2]]}, "x, y, z"), ({"reach_mm": 0}, "above 0"),
                      ({"where": [{"box": [0, 0, 0, 1, 1, 1]}], "radius_mm": 3}, "own extent"),
                      ({"where": [{"point": [1, 2, 3]}]}, "radius_mm"), ({"where": [{"box": [0, 0, 0, 1, 1, 0]}]}, "no volume"),
                      ({"where": [{"box": [0, 0, 0, 1, 1, 1], "size": 3}]}, "as given"), ({"faces": ["W3"]}, "F12"),
                      ({"faces": ["F1"], "radius_mm": 3}, "own extent")):
        with pytest.raises(ValueError, match=word):
            FA.area(bad)


# ------------------------------------------------------------------------------------------------- hex core
STACK_MM = sum(0.2 * 1.2 ** k for k in range(5))


def _spotted(root, scene, places=((24.0, 24.0, 0.0),), **more):
    return SC.say(root / "builds" / "b1", {"kind": "fill", "why": "no", "count": len(places), "at_mm": [list(p) for p in places],
                                           "kept": ["wall", "cubes"], "filled_with": "hxt", **more}, scene)


def _scene(root):
    (root / "scene").mkdir(exist_ok=True)
    (root / "scene" / "scene.npz").write_bytes((root / "scene.npz").read_bytes())
    return root / "scene" / "scene.npz"


def _grown(ws, spec):
    rec: dict = {}
    return BM.layered_wall(ws, spec, rec), rec


BALL, BOX = [11.3, 7.9, 0.0], [30.5, 30.5, 47.0, 44.5, 44.5, 49.0]
AREAS = {"at_mm and reach_mm": ({"at_mm": [BALL], "reach_mm": 6.17}, lambda V: np.linalg.norm(V - BALL, axis=1) <= 6.17),
         "at_mm and radius_mm": ({"at_mm": [BALL], "radius_mm": 6.17}, lambda V: np.linalg.norm(V - BALL, axis=1) <= 6.17),
         "where, a point": ({"where": [{"point": BALL, "radius_mm": 5.3}]}, lambda V: np.linalg.norm(V - BALL, axis=1) <= 5.3),
         "where, a box": ({"where": [{"box": BOX}]}, lambda V: ((V >= BOX[:3]) & (V <= BOX[3:])).all(axis=1)),
         "faces": ({"faces": ["F1"]}, lambda V: np.abs(V[:, 2]) < 1e-9),
         "radius_mm alone": ({"radius_mm": 5.3}, lambda V: np.linalg.norm(V - [24, 24, 0], axis=1) <= 5.3),
         "a box and a ball": ({"where": [{"box": BOX}], "at_mm": [BALL], "reach_mm": 6.17},
                              lambda V: (np.linalg.norm(V - BALL, axis=1) <= 6.17) | ((V >= BOX[:3]) & (V <= BOX[3:])).all(axis=1))}


@pytest.mark.parametrize("what, asked", [("height", 0.37), ("height", 0.0), ("count", 3), ("count", 0)])
@pytest.mark.parametrize("area", AREAS)
def test_layers_reach_the_file_and_the_columns_there_and_no_others(case, area, what, asked):  # noqa: F811
    root, ws, scene = case
    npz = _scene(root)
    whole, _rec = _grown(ws, {**PLAN})
    SF.note_heights(ws, whole, PLAN)
    (root / "was").mkdir()
    (root / "was" / SF.COLUMNS).write_bytes((ws / SF.COLUMNS).read_bytes())
    _spotted(root, scene)
    given, there = AREAS[area]
    fix = {"id": "C1", "op": "fix_spot", "base": "b1", "how": "layers", what: asked, **given}
    assert SC.problems(fix) == []
    why, reach = SC.before(fix, ws.parent, npz)
    assert not why and reach["columns_there"] == int(there(whole.V).sum()) and 0 < reach["wall_reached_pct"] < 60
    assert SC.arm(root, ws.parent, [fix], resumed=True) == ""
    row = P.read_spec(ws)["spot_fixes"][0]                          # the mesher's own file
    assert row[what] == asked and [*row["places"], *row["boxes"], *row["faces"]]
    for x in row["places"]:
        assert x[3] == given.get("reach_mm", given.get("radius_mm", (given.get("where") or [{}])[0].get("radius_mm")))
    got, _rec = _grown(ws, P.read_spec(ws))
    on, before = there(got.V), SF.read_columns(root / "was")
    h, h0 = got.heights(np.arange(len(got.V))), whole.heights(np.arange(len(got.V)))
    if what == "count" and asked:           # the first three of its layers, each as high as it was
        assert (got.counts()[on] == asked).all() and np.array_equal(h[on][:, :asked + 1], h0[on][:, :asked + 1])
        assert np.array_equal(got.s, whole.s)
    else:
        assert (got.s[on] <= asked + 1e-9).all() and np.median(got.s[on]) == pytest.approx(asked, abs=1e-6)
    # outside: only the ring that steps down to it is lower, everything past it stands as it did
    # (three wall cells of 4 mm; down to bare wall the builder steps down half as much again a cell)
    far = np.linalg.norm(got.V[:, None] - got.V[on][None], axis=2).min(axis=1) > (13.0 if asked else 36.0)
    assert far.any() and np.array_equal(h[far], h0[far]) and (got.counts()[far] == whole.n).all()
    m = FM.columns(before, SF.read_columns(ws), np.where(on, asked, np.inf))
    assert m["changed_there"] == int(on.sum()) and m["as_they_were"] >= int(far.sum()) and m["layers_there_before"] == [5, 5, 5]
    assert m["layers_there_now"][1] == (asked if what == "count" else 5 if asked else 0)
    said = FM.columns_words(m)
    assert 0 <= m["beside_changed_by_share"][0] <= m["beside_changed_by_share"][1] <= 1 and "at most" in said
    assert f"{int(on.sum()):,} of {len(got.V):,} columns" in said and "it was" in said


def test_the_same_places_hold_where_gmsh_grows_the_layers(tmp_path):
    """gmsh's own extrusion (the fan's way): a box and a face are thinned there and nowhere else."""
    V, T, _tri = _box()
    np.savez(tmp_path / SF.FACES, X=V, T=T, F=np.where(V[T][:, :, 2].max(axis=1) == 0, 1, 2))
    fixes = [{"id": "C1", "how": "layers", "count": 0, "height": 0.37, "places": [], "boxes": [[*BOX, 0.37]], "faces": []},
             {"id": "C2", "how": "layers", "count": 0, "height": 0.53, "places": [], "boxes": [], "faces": ["F1"]}]
    assert SF._collapse(tmp_path, {**PLAN, SF.FIXES: fixes}) == "A2"
    got = BM._collapse(tmp_path, V, np.ones(len(V)), rec := {}, T)
    want = np.ones(len(V))
    want[AREAS["faces"][1](V)] = 0.53
    want[AREAS["where, a box"][1](V)] = 0.37
    assert np.array_equal(got, want) and [r["columns"] for r in rec["spot_layers"]] == [int((want == 0.37).sum()), int((want == 0.53).sum())]


@pytest.mark.parametrize("bad, word", [
    ({"count": 6}, "has 5 layers"), ({"count": 5}, "hold 5 layers or fewer"), ({"height": 0.01}, "thinnest"), ({"height": 1.0}, "change nothing"),
    ({"count": 0, "at_mm": [[24, 24, -30.0]], "reach_mm": 4.0}, "nearest is 30 mm"),
    ({"count": 0, "where": [{"box": [90, 90, 90, 99, 99, 99]}]}, "no wall in the box")])
def test_a_layer_fix_that_cannot_hold_is_known_before_a_build(case, bad, word):  # noqa: F811
    root, ws, scene = case
    npz = _scene(root)
    SF.note_heights(ws, _grown(ws, {**PLAN})[0], PLAN)
    _spotted(root, scene)
    assert word in SC.before({"id": "C1", "how": "layers", "base": "b1", **bad}, ws.parent, npz)[0]


FULL = {**PLAN, "far_m": 0.128, "min_m": 0.002, "growth_rate": 0.2, "domain_min": [-0.5] * 3, "domain_max": [0.548] * 3}


@pytest.mark.parametrize("where, shape", [({"where": [{"box": BOX}]}, {"box": [v * 1e-3 for v in BOX]}),
                                          ({"where": [{"point": BALL, "radius_mm": 5.3}]}, {"sphere": [*(v * 1e-3 for v in BALL), 5.3e-3]}),
                                          ({"at_mm": [BALL], "reach_mm": 6.17}, {"sphere": [*(v * 1e-3 for v in BALL), 6.17e-3]})])
def test_finer_cells_reach_the_cubes_and_the_band_at_the_size_asked(case, where, shape):  # noqa: F811
    from meshpipeline.engines.bodyfit.hexcore_block import cube_steps
    root, ws, scene = case
    npz = _scene(root)
    P.write_spec(ws, FULL)
    _spotted(root, scene)
    fix = {"id": "C1", "op": "fix_spot", "base": "b1", "how": "finer_cells", "size_mm": 0.83, **where}
    assert SC.problems(fix) == [] and SC.before(fix, ws.parent, npz)[0] == ""
    assert "none finer" in SC.before({**fix, "size_mm": 500.0}, ws.parent, npz)[0]
    assert SC.arm(root, ws.parent, [fix], resumed=True) == ""
    spec = P.read_spec(ws)
    (key, v), = shape.items()
    assert spec["regions"][0]["m"] == pytest.approx(0.83e-3) and spec["regions"][0][key] == pytest.approx(v)
    # finer than the wall's 4 mm cells: cut that fine (held at the wall cell, nothing changed there: 22 Dec)
    core = HX.plan_core(spec)
    level = core["region_levels"][0]
    assert core["cube_max_m"] / 2 ** level <= 0.83e-3 < core["cube_max_m"] / 2 ** (level - 1) and level > core["levels"]
    top, smaller = cube_steps(spec, core, _box()[2] * 1e-3, np.full(3, core["cube_max_m"]))
    middle = np.asarray([np.mean([v[:3], v[3:]], axis=0) if key == "box" else v[:3], [0.4] * 3])        # (in it, and far from it)
    assert top == level and [smaller(lv, middle, np.full(2, 1e3)).tolist() for lv in (level - 1, level)] == [[True, False], [False, False]]


def test_growing_every_column_again_is_asked_for_by_name_and_only_where_gmsh_extruded_them(case):  # noqa: F811
    root, ws, scene = case
    npz = _scene(root)
    raw = _spotted(root, scene, grown_by="gmsh")
    raw = json.loads((root / "builds" / "b1" / SC.FILE).read_text()) if not isinstance(raw, dict) else raw
    assert "columns" in SC.ways(raw)["again"].by and "columns" not in SC.ways({**raw, "grown_by": ""})["again"].by
    fix = {"id": "C1", "base": "b1", **SC.own({"how": "again", "by": "columns"}, raw)}
    assert SC.problems(fix) == [] and "whole wall" in SC.before(fix, ws.parent, npz)[1]["changes"]
    assert SC.arm(root, ws.parent, [fix], resumed=True) == "" and SF.fixes(P.read_spec(ws), "columns") == [{"id": "C1", "how": "columns"}]
    _spotted(root, scene)
    assert "already" in SC.before(fix, ws.parent, npz)[0]


def test_the_filler_named_by_either_word_is_the_one_that_runs(case):  # noqa: F811
    root, ws, scene = case
    npz = _scene(root)
    _spotted(root, scene)
    for word in ("fill", "volume_mesher"):
        fix = {"id": "C1", "op": "fix_spot", "base": "b1", "how": "fill_with", word: "delaunay"}
        assert SC.problems(fix) == [] and SC.before(fix, ws.parent, npz)[0] == ""
        assert SC.arm(root, ws.parent, [fix], resumed=True) == "" and SF.filler(P.read_spec(ws)) == 1
    assert "that stopped" in SC.before({**fix, "volume_mesher": "hxt"}, ws.parent, npz)[0]
    assert "gave two" in SC.problems({**fix, "fill": "hxt"})[0] and SC.problems({"how": "fill_with", "volume_mesher": "frontal"})
    # and the row says the one that ran, never the one asked
    row = SC.fix_rows([fix], {"filler_ran": "hxt"})[0]
    assert not row["done"] and "delaunay was asked and hxt ran" in row["note"]
    assert SC.fix_rows([fix], {"filler_ran": "delaunay"})[0]["note"] == "filled with delaunay"
    assert "changed nothing yet" in SC.fix_rows([fix], {})[0]["note"]


def test_every_fact_a_stop_promises_is_there_or_named_unknown(case):  # noqa: F811
    root, ws, scene = case
    got = _spotted(root, scene, layer_share_unknown="it stopped before the layers were grown")
    assert got["places"][0]["layers_share_now"] == "unknown: it stopped before the layers were grown"
    assert got["places"][0]["room_mm"].startswith("unknown")
    SF.note_heights(ws, _grown(ws, {**PLAN})[0], PLAN)
    share = SF._heights_at(ws, [[24.0, 24.0, 0.0]], 4.0)
    got = _spotted(root, scene, layer_share=share)["places"][0]
    assert got["layers_share_now"] == 1.0 and got["room_mm"].startswith("open") and got["wall_cell_there_mm"] == pytest.approx(4.55, abs=0.2)
    # two walls across a 10 mm slot: the room is the slot
    V, T, _t = _box()
    np.savez(ws / SF.COLUMNS, V=np.vstack([V, V + [0, 0, -58.0]]), T=np.vstack([T, T + len(V)]), s=np.ones(2 * len(V)), H=[0, 1.0])
    assert _spotted(root, scene)["places"][0]["room_mm"] == pytest.approx(10.0)


def test_fewer_layers_at_a_place_leave_a_wall_gmsh_extruded_as_high_as_it_was(tmp_path):
    """gmsh's extrusion has one count for the whole wall: its columns are then built one by one, none higher than it was."""
    V, T, tri = _box()
    BM._write_stl(tmp_path / "bodyfit_surface.stl", tri)
    spec = {**PLAN, "layer_route": "A", SF.FIXES: [{"id": "C1", "how": "layers", "count": 2, "height": 0.0, "faces": [], "boxes": [],
                                                                    "places": [[*BALL, 6.17, 0.0]]}]}
    P.write_spec(tmp_path, spec)
    had = np.where(V[:, 2] > 40, 0.4, 0.9)
    SF.note_columns(tmp_path, spec, V, T, had, _grown(tmp_path, {**PLAN})[0].H)
    (tmp_path / SF.COLUMNS).replace(tmp_path / SF.COLUMNS_BEFORE)
    got, rec = _grown(tmp_path, spec)
    now = np.where(got.V[:, 2] > 40, 0.4, 0.9)
    assert (got.s <= now + 1e-9).all() and np.median(got.s[got.V[:, 2] > 47]) == pytest.approx(0.4)
    on = np.linalg.norm(got.V - BALL, axis=1) <= 6.17
    assert (got.counts()[on] == 2).all() and rec["spot_layers"][0]["columns"] == int(on.sum())
    assert SF.grown_by_gmsh(tmp_path, {**spec, "layer_route": "P"}, V) is None


@pytest.mark.parametrize("asked", [2, 0])
def test_layers_taken_away_at_a_place_leave_every_other_column_gmsh_extruded_where_it_stood(tmp_path, asked):
    """The fan's wall is gmsh's own extrusion: its columns are taken over as they stand, not grown again (lab, 22 Dec: grown
    again for one place, 132,079 of 214 + 132,079 came out lower, the middle one by 0.44 of its height)."""
    import gmsh
    V, T, tri = _box()
    BM._write_stl(tmp_path / "bodyfit_surface.stl", tri)
    spec = {**PLAN, "layer_route": "A"}
    n, hs = PLAN["layers"], PL.stack_heights(PLAN["first_m"] * 1e3, PLAN["layer_growth"], PLAN["layers"])
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("vol")
        gmsh.merge(str(tmp_path / "bodyfit_surface.stl"))
        wall, geo = gmsh.model.getEntities(2), gmsh.model.geo
        grown = BM._grow(gmsh, wall[0][1], hs[1:], {}, tmp_path, spec, False)
        view = GL.view(gmsh, grown.tags.tolist(), gmsh.model.getCurrent(), grown.U)
        got = geo.extrudeBoundaryLayer(wall, [1] * n, hs[1:].tolist(), True, False, view)
        geo.synchronize()
        gmsh.model.mesh.generate(2)
        top = next(t for d, t in got if d == 2)
        SF.note_tops(tmp_path, gmsh, wall[0][1], top)
        made = gmsh.model.mesh.getNodes(2, top, includeBoundary=True)[1].reshape(-1, 3)
    finally:
        gmsh.finalize()
    (tmp_path / SF.COLUMNS).replace(tmp_path / SF.COLUMNS_BEFORE)
    extruded = (tmp_path / SF.COLUMNS_BEFORE).read_bytes()
    spec[SF.FIXES] = [{"id": "C1", "how": "layers", "count": asked, "height": 0.0, "faces": [], "boxes": [], "places": [[*BALL, 6.17, 0.0]]}]
    P.write_spec(tmp_path, spec)
    now, rec = _grown(tmp_path, spec)
    on = np.linalg.norm(now.V - BALL, axis=1) <= 6.17
    past = np.linalg.norm(now.V[:, None] - now.V[on][None], axis=2).min(axis=1) > (13.0 if asked else 36.0)
    assert rec["as_extruded"] and (now.counts()[on] == asked).all() and past.any()
    tops = now.V + now.D * now.heights(np.arange(len(now.V)))[:, -1][:, None]
    assert np.abs(tops[past][:, None] - made[None]).max(axis=2).min(axis=1).max() < 1e-6 * hs[-1]
    # and the build after this one goes on from the columns as they stood before the fix
    (tmp_path / SF.COLUMNS).replace(tmp_path / SF.COLUMNS_BEFORE)
    again, rec = _grown(tmp_path, {**spec, SF.RESUME: True, SF.FIXES: []})
    assert rec["columns_kept"] and (again.counts() == n).all()
    # also where some of them are broken: the rest of the wall is never grown again unasked - and it is when Opus asks that
    (tmp_path / SF.KEPT).write_text(json.dumps({SF.GROWN_BROKEN: True}))
    assert SF.least_height(tmp_path, spec, []) == PL.MIN_SCALE and SF._collapse(tmp_path, spec) == "P" and SF._way(spec, "") == "A"
    (tmp_path / SF.COLUMNS_BEFORE).write_bytes(extruded)
    assert _grown(tmp_path, spec)[1]["as_extruded"]
    every = {**spec, SF.RESUME: True, SF.FIXES: [{"id": "C2", "how": "columns"}, *spec[SF.FIXES]]}
    got, rec = _grown(tmp_path, every)
    assert SF._way(every, "") == "P" and "as_extruded" not in rec and "columns_kept" not in rec and (got.counts()[on] == asked).all()


@pytest.mark.parametrize("where", [{"faces": ["F1"]}, {"places": [[*BALL, 6.17, 0.31]]}])
def test_a_height_at_a_place_or_on_a_face_reaches_the_columns_gmsh_is_given(tmp_path, where):
    """Route A2: the columns settled for gmsh are lowered where the fix says, by its place or by its face, and no others."""
    import gmsh
    V, _T, tri = _box()
    BM._write_stl(tmp_path / "bodyfit_surface.stl", tri)
    np.savez(tmp_path / SF.FACES, X=tri.reshape(-1, 3), T=np.arange(3 * len(tri)).reshape(-1, 3), F=np.where((tri[:, :, 2] == 0).all(axis=1), 1, 2))
    spec = {**PLAN, "layer_route": "A2", SF.FIXES: [{"id": "C1", "how": "layers", "height": 0.31, **where}]}
    assert SF._collapse(tmp_path, spec) == "A2"
    hs = PL.stack_heights(PLAN["first_m"] * 1e3, PLAN["layer_growth"], PLAN["layers"])
    made = []
    for again in (False, True):
        gmsh.initialize(["-noenv"], interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.model.add("vol")
            gmsh.merge(str(tmp_path / "bodyfit_surface.stl"))
            BM._grow(gmsh, gmsh.model.getEntities(2)[0][1], hs[1:], {}, tmp_path, spec, again)
        finally:
            gmsh.finalize()
        made.append(SF.read_columns(tmp_path))
    was, now = made
    on = was["V"][:, 2] == 0 if "faces" in where else np.linalg.norm(was["V"] - BALL, axis=1) <= 6.17
    far = np.linalg.norm(was["V"][:, None] - was["V"][on][None], axis=2).min(axis=1)
    past = far > 30                 # (the heights come up round it over a few nodes, by the layers own rule)
    assert on.any() and past.any() and (now["s"][on] <= 0.31 + 1e-9).all() and np.array_equal(now["s"][past], was["s"][past])
    assert np.allclose(np.linalg.norm(now["D"], axis=1), np.linalg.norm(was["D"], axis=1), atol=1e-9) or (np.linalg.norm(now["D"], axis=1) >= 1 - 1e-9).all()


def test_the_way_gmsh_grows_them_keeps_its_heights_too(tmp_path):
    V, T, _t = _box(4)
    SF.note_columns(tmp_path, {**PLAN}, V, T, np.full(len(V), 0.25), np.array([0.0, 0.4, 1.0]))
    got = SF.read_columns(tmp_path)
    assert got["H"].tolist() == [0.0, 0.4, 1.0] and SF._heights_at(tmp_path, [[0, 0, 0.1]], 1.0) == [0.25]
    assert got["layers"].tolist() == [2] * len(V)


def test_two_fixes_on_one_stop_go_on_from_it(case):  # noqa: F811
    root, ws, _scene_ = case
    (ws.parent / "spot.json").write_text("{}")
    two = [{"id": f"C{k}", "op": "fix_spot", "base": "b1", "how": "layers", "count": 0, "at_mm": [[k, 0, 0]], "reach_mm": 3} for k in (1, 2)]
    out = root / "builds" / "b2"
    out.mkdir()
    assert SC.go_on(root, out, two, {}) and not SC.go_on(root, out, [*two, {"id": "C9", "op": "size", "size_mm": 2}], {})


# ------------------------------------------------------------------------------------------------- Snappy
def _snappy(tmp_path, fix, **stop):
    run = _run(tmp_path)
    _build(run, "b1", SIZE, ["castellated", "snapped"])
    (run / "builds/b1/plan.json").write_text(json.dumps({"controls": SIZE, "configured": GOT}))
    (run / "builds/b1/spot.json").write_text(json.dumps({"at_mm": [[50, 50, 0]], "kind": "layered", **stop}))
    ctl = [*SIZE, {"id": "C2", "op": "fix_spot", "base": "b1", **fix}]
    assert FS.problems(ctl[-1]) == []
    why, reach = FS.before(ctl[-1], run / "builds" / "b1", run / "scene" / "scene.npz")
    assert not why, why
    rows: list = []
    c = _build(run, "b2", ctl)
    FS.write(c, run, ctl, GOT, run / "scene" / "scene.npz", rows, [])
    return (c / "system" / "snappyHexMeshDict").read_text(), json.loads((c / ST.PLAN).read_text()), rows[0]["note"], reach


WHERE = {"box": ({"where": [{"box": [10, 20, -3, 41, 42.5, 3]}]}, "min (0.01 0.02 -0.003); max (0.041 0.0425 0.003)",
                 {"boxes": [[0.01, 0.02, -0.003, 0.041, 0.0425, 0.003]]}),
         "point": ({"where": [{"point": [11, 12, 0], "radius_mm": 3.17}]}, "centre (0.011 0.012 0); radius 0.00317",
                   {"spheres": [[0.011, 0.012, 0, 0.00317]]}),
         "at_mm": ({"at_mm": [[11, 12, 0]], "reach_mm": 3.17}, "centre (0.011 0.012 0); radius 0.00317", {"spheres": [[0.011, 0.012, 0, 0.00317]]}),
         "radius_mm": ({"radius_mm": 3.17}, "centre (0.05 0.05 0); radius 0.00317", {"spheres": [[0.05, 0.05, 0, 0.00317]]}),
         "faces": ({"faces": ["F2"]}, "fix0.stl { type triSurfaceMesh; name fix0f; }", {"faces": [2]})}


@pytest.mark.parametrize("where", WHERE)
def test_snappy_cells_and_layers_reach_the_case(tmp_path, where):
    given, in_dict, in_plan = WHERE[where]
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    text, _plan, note, reach = _snappy(tmp_path / "a", {"how": "cells", "size_mm": 0.37, **given})
    assert in_dict in text and "1e15 6" in text or where == "faces" and " 6)" in text        # 2 mm halved 3 times: 0.25, under 0.37
    assert reach["cells_will_be_mm"] == 0.25 and "0.25 mm" in note and "0.37 mm asked" in note
    _text, plan, note, _r = _snappy(tmp_path / "b", {"how": "layers", "count": 7, **given})
    assert plan["areas"][0]["layers"] == 7 and note.startswith("7 layers")
    for k, v in in_plan.items():
        assert np.allclose(plan["areas"][0][k], v)


def test_snappy_settings_reach_the_case_a_nought_too(tmp_path):
    text, _p, note, _r = _snappy(tmp_path, {"how": "snap", "tolerance": 4.7, "iterations": 37, "feature_iterations": 23, "smoothing": 0})
    for word in ("nSmoothPatch 0;", "tolerance 4.7;", "nSolveIter 37;", "nFeatureSnapIter 23;"):
        assert word in text
    assert "tolerance 4.7 (was 2)" in note and "smoothing 0 (was 3)" in note


def test_what_snappy_cannot_carry_out_is_refused_before_a_build(tmp_path):
    run = _run(tmp_path)
    c = _build(run, "b1", SIZE)
    (c.parent / "plan.json").write_text(json.dumps({"controls": SIZE, "configured": GOT}))
    was, npz = c.parent, run / "scene" / "scene.npz"
    for fix, word in (({"how": "cells", "size_mm": 2.0, "at_mm": [[1, 1, 0]]}, "finer means 1 mm or under"),
                      ({"how": "cells", "size_mm": 0.5}, "say where"),
                      ({"how": "layers", "count": 1, "at_mm": [[1, 1, 50]], "reach_mm": 2}, "nearest is 50 mm"),
                      ({"how": "snap", "tolerance": 2.0, "iterations": 50}, "exactly these settings")):
        assert word in FS.before(fix, was, npz)[0], fix
    for fix, word in (({"how": "layers", "count": 2.5}, "whole number"), ({"how": "snap", "iterations": 3.5}, "whole number"),
                      ({"how": "snap", "tolerance": -1}, "above 0"), ({"how": "cells", "size_mm": 0}, "above 0")):
        assert word in FS.problems(fix)[0], fix
    assert DICT.count("tolerance 2.0;") == 1


# ------------------------------------------------------------------------------------------------- FEA and the CFD wall
@pytest.fixture()
def block():
    import gmsh
    gmsh.initialize(["-noenv"], interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.occ.addBox(0, 0, 0, 20, 12, 7)
    gmsh.model.occ.synchronize()
    for k, v in {"Mesh.MeshSizeMax": 2.0, "Mesh.MeshSizeMin": 1.5}.items():
        gmsh.option.setNumber(k, v)
    gmsh.model.mesh.generate(2)
    yield gmsh
    gmsh.finalize()


@pytest.mark.parametrize("mesher", ["FEA", "CFD wall"])
@pytest.mark.parametrize("size", [0.83, 3.4])       # (under the smallest and over the largest size in force)
def test_a_face_comes_out_at_the_size_asked_by_the_mesher_named_and_the_others_stay(block, monkeypatch, mesher, size):
    from meshpipeline.engineer.surface_cross import again
    from meshpipeline.engines.bodyfit import wall_spot as WS
    was, by = WS.face_states(block), []
    real = block.model.mesh.setAlgorithm
    monkeypatch.setattr(block.model.mesh, "setAlgorithm", lambda *a: (by.append(a), real(*a)))
    if mesher == "FEA":
        note = SPOT.fix(block, {"how": "remesh", "faces": ["F5"], "size_mm": size, "mesher": "meshadapt"}, cores=1)
    else:
        rec: dict = {}
        WS.apply(block, {"id": "C1", "faces": ["W5"], "size_mm": size, "mesher": "meshadapt", "growth": 0.3}, rec, again=again)
        note = rec["fixes"][0]["note"]
    now = WS.face_states(block)
    e = WS.face_mesh(block, [5])["edge_mm"]
    assert by == [(2, 5, 1)] and e[1] == pytest.approx(size, rel=0.35)
    beside = {int(f) for _d, c in block.model.getBoundary([(2, 5)], combined=False, oriented=False)
              for f in block.model.getAdjacencies(1, abs(c))[0]} - {5}
    assert {f for f in now if now[f] != was[f]} == beside | {5}
    assert f"middle {e[1]:g} mm" in note and f"The other {len(now) - len(beside) - 1} faces are as they were" in note


def test_the_filler_and_the_parts_named_are_the_ones_gmsh_is_given(block):
    for word, n in (("volume_mesher", 4), ("fill", 1)):
        SPOT.fix(block, {"how": "fill_with", word: {4: "frontal", 1: "delaunay"}[n]}, cores=1)
        assert block.option.getNumber("Mesh.Algorithm3D") == n
    from meshpipeline.engineer.gmsh_prep import APART_ATTRIBUTE
    SPOT.fix(block, {"how": "fill_apart", "parts": ["P1"]}, cores=1)
    assert block.model.getAttribute(APART_ATTRIBUTE) == ["1"]


def test_a_bad_size_beside_a_good_mesher_is_not_let_through():
    for c in ({"size_mm": 0, "mesher": "delaunay"}, {"size_mm": 1.0, "mesher": "hxt"}):
        assert SPOT.problems({"how": "remesh", "faces": ["F1"], **c})


def test_the_filler_that_stopped_is_not_tried_again_on_the_same_surface(tmp_path):
    (tmp_path / "spot.json").write_text(json.dumps({"filled_with": "hxt"}))
    assert "do the same again" in SPOT.before({"how": "fill_with", "fill": "hxt"}, tmp_path, tmp_path)[0]
    assert SPOT.before({"how": "fill_with", "fill": "delaunay"}, tmp_path, tmp_path) == ("", {"filled_when_it_stopped": "hxt"})


def test_a_wall_fix_says_what_came_of_it(tmp_path):
    (tmp_path / "case").mkdir()
    (tmp_path / "case" / "bodyfit_surface.json").write_text(json.dumps({"fixes": [{"id": "C1", "done": True, "note": "meshed again at 1 mm. measured: 5"},
                                                                                  {"id": "C2", "done": False}]}))
    ctl = [{"id": f"C{k}", "op": "fix_wall", "how": "remesh", "faces": [f"F{k}"]} for k in (1, 2)] \
        + [{"id": "C3", "op": "fix_wall", "how": "wrap", "size_mm": 0.6}]
    rows = [{"id": c["id"], "op": "fix_wall", "done": True, "note": "asked"} for c in ctl]
    CW.done(tmp_path, ctl, rows, {"wrap": {"alpha_mm": 0.75}})
    assert rows[0]["note"] == "F1: meshed again at 1 mm. measured: 5" and not rows[1]["done"] and "nothing changed" in rows[1]["note"]
    assert "made at 0.75 mm, you asked no finer than 0.6" in rows[2]["note"]


# ------------------------------------------------------------------------------------------------- the session, and the mesh
@pytest.fixture()
def live(case):  # noqa: F811
    from meshpipeline.engineer.routes.hexcore import HexCore
    from meshpipeline.engineer.session import EngineerSession
    root, ws, scene = case
    _scene(root)
    SF.note_heights(ws, _grown(ws, {**PLAN})[0], PLAN)
    _spotted(root, scene)
    s = EngineerSession.__new__(EngineerSession)
    s.dir, s.t, s.session_id = root, {"warnings": []}, "t"
    s.routes = {"bodyfit": SimpleNamespace(fixer=HexCore.fixer)}
    s.s = {"engine": "bodyfit", "builds": {"b1": {"ok": False}}, "controls": [], "next_control": 1}
    s._checker = lambda: SimpleNamespace(review=lambda c: (SC.problems(c), []))
    return s


BOTH = ("box", "radius")


def test_the_fans_own_ask_is_carried_out_or_refused_never_dropped(live):
    ask = {**SAID, "how": "layers", "height": 0.3, "why": "only at these spots"}
    said = live._t_fix_spot({**ask, "box": BOX, "radius": 4}, None)["refused"]
    assert all(k in said for k in BOTH) and "goes in where" in said and not live.s["controls"]
    got = live._t_fix_spot({**ask, "where": [{"box": BOX}]}, None)
    assert got["next"] == "build" and got["it_reaches"]["wall_reached_pct"] < 5 and live.s["controls"][0]["where"] == [{"box": BOX}]
    assert got["it_reaches"]["would_be_lowered"] == got["it_reaches"]["columns_there"]
    assert "change nothing" in live._t_fix_spot({**ask, "height": 1.0}, None)["refused"]
    assert "thinnest" in live._t_fix_spot({**ask, "height": 1e-3}, None)["refused"]


def test_the_finished_mesh_is_read_in_the_area_and_beside_it(tmp_path):
    from tests.unit.engines.test_layer_census import _write_column_mesh
    case_ = tmp_path / "case"
    _write_column_mesh(case_ / "constant" / "polyMesh", [0.05, 0.06, 0.072, 1.0, 1.0, 1.0], nx=4)
    m = FM.on_mesh(case_, ["wall"], 3, {"boxes": [[0, 0, -1, 2, 2, 1]]})
    assert m["wall_there"] == {"faces": 4, "layers": 3.0, "stack_mm": 182.0, "first_layer_mm": 50.0}
    assert m["wall_elsewhere"]["faces"] == 12 and m["wall_reached_pct"] == 25.0
    assert m["cells_there"] == 16 and m["cells"] == 96                       # three layers and the cell over them, four columns
    said = FM.on_mesh_words(m)
    assert "4 wall faces (25% of them) 3 layers, 182 mm high" in said and re.search(r"the rest of the wall has 3", said)
    assert FM.on_mesh(tmp_path / "none", ["wall"], 3, {"boxes": []})["cells"].startswith("unknown")


def test_the_thinnest_height_is_the_builders_own(tmp_path):
    assert SF.least_height(tmp_path, {**PLAN, "layer_route": "A"}, [{"places": [[0, 0, 0, 1, 0.3]]}]) == BM.MIN_SCALE
    assert SF.least_height(tmp_path, {**PLAN, "layer_route": "A"}, [{"count": 2, "places": [[0, 0, 0, 1, 0]]}]) == PL.MIN_SCALE
    assert SF.least_height(tmp_path, PLAN, []) == PL.MIN_SCALE


def test_every_openfoam_build_hands_its_commands_on_so_that_what_a_fix_did_is_measured(tmp_path, monkeypatch):
    from meshpipeline.engineer.routes import foam_cfd as F
    from meshpipeline.engineer.routes import netgen_cfd as NC
    from meshpipeline.engineer.routes import passage_cfd as PC
    from meshpipeline.engineer.routes import vmtk_cfd as VC
    asked = [{"op": "fix_spot", "how": "cells", "size_mm": 0.4, "at_mm": [[1, 2, 3]], "reach_mm": 2.0, "id": "C1"}]
    seen: list[dict] = []
    (tmp_path / "scene").mkdir()
    (tmp_path / "scene" / "scene.json").write_text(json.dumps({"faces": [], "parts": []}))

    def stops(self, *a, **k):
        seen.append(next(x for x in a if isinstance(x, dict) and "unit_to_mm" in x))
        raise RuntimeError("far enough")
    routes = (F.SnappyCfd, F.CfMeshCfd, NC.NetgenCfd, VC.VmtkCfd)
    for cls in routes:
        monkeypatch.setattr(cls, "_stage" if issubclass(cls, PC.PassageCfd) else "_configure", stops)
        with contextlib.suppress(RuntimeError):
            cls(tmp_path / "p.step").build(tmp_path, cls.name, asked)
    assert [(job["engine"], job["controls"]) for job in seen] == [(cls.name, asked) for cls in routes]
